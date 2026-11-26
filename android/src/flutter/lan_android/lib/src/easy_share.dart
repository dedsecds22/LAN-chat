import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';

import 'peer_session.dart';

class EasyShare extends ChangeNotifier {
  static const int receiveLimit = 50 * 1024 * 1024;
  static const int sendLimit = 10 * 1024 * 1024 * 1024;
  static const int chunkSize = 8192;
  static const int window = 32;
  final PeerSession peer;
  final void Function(String) status;
  Map<String, dynamic>? incoming;
  String? outgoing;
  BytesBuilder? _buffer;
  int _bytes = 0;
  int _index = 0;
  int _sequence = 0;
  final List<Map<String, dynamic>> _answers = [];
  Completer<void>? _response;
  String? _remoteError;
  Timer? _timer;
  bool _closed = false;

  EasyShare(this.peer, this.status) {
    peer.addListener(_peerChanged);
  }

  bool get busy => incoming != null || outgoing != null;
  bool get awaitingApproval => incoming != null && _buffer == null;

  void _peerChanged() {
    if (!peer.open && busy) {
      _clearIncoming();
      if (_response != null && !_response!.isCompleted) _response!.complete();
      _remoteError = 'A kapcsolat megszakadt.';
      status('EasyShare: a kapcsolat megszakadt.');
      _changed();
    }
  }

  void _changed() { if (!_closed) notifyListeners(); }

  Future<void> chooseAndSend() async {
    if (!peer.open || busy) throw StateError('A fájlátvitel nem indítható.');
    final chosen = await FilePicker.platform.pickFiles();
    if (chosen == null) return;
    final file = chosen.files.single;
    if (file.path == null) throw StateError('A kiválasztott fájl nem olvasható.');
    if (file.size > sendLimit) throw StateError('A küldési korlát 10 GiB.');
    if (!peer.open || busy) throw StateError('A kapcsolat vagy az átviteli állapot megváltozott.');
    final id = 'easy-${DateTime.now().microsecondsSinceEpoch}-${++_sequence}';
    outgoing = id;
    _remoteError = null;
    _answers.clear();
    _changed();
    RandomAccessFile? source;
    try {
      await peer.sendData({'type': 'easy_offer', 'id': id, 'name': file.name, 'size': file.size});
      status('EasyShare: várakozás a partnerre: ${file.name}');
      var answer = await _wait();
      if (answer['type'] == 'easy_reject' || answer['type'] == 'easy_error') {
        status('EasyShare: ${answer['error'] ?? 'a partner elutasította a fájlt.'}');
        return;
      }
      if (answer['type'] != 'easy_accept') throw const FormatException('Váratlan válasz');
      source = await File(file.path!).open();
      var offset = 0;
      var index = 0;
      while (offset < file.size) {
        for (var i = 0; i < window && offset < file.size; i++) {
          if (_remoteError != null) throw StateError(_remoteError!);
          final bytes = await source.read(chunkSize);
          if (bytes.isEmpty || offset + bytes.length > file.size) throw StateError('A fájl mérete megváltozott.');
          await peer.sendData({'type': 'easy_chunk', 'id': id, 'index': index++, 'data': base64Encode(bytes)});
          offset += bytes.length;
        }
        answer = await _wait();
        if (answer['type'] == 'easy_error') throw StateError('${answer['error']}');
        if (answer['type'] != 'easy_ack' || answer['index'] != index) throw const FormatException('Hibás fájl-visszaigazolás');
        status('EasyShare küldés: $offset/${file.size} bájt');
      }
      await peer.sendData({'type': 'easy_end', 'id': id, 'index': index});
      answer = await _wait();
      if (answer['type'] != 'easy_complete') throw StateError('${answer['error'] ?? 'A fogadás sikertelen.'}');
      status('EasyShare: a fájl megérkezett.');
    } catch (error) {
      if (peer.open) {
        try {
          await peer.sendData({'type': 'easy_error', 'id': id, 'error': '$error'});
        } catch (sendError) {
          status('EasyShare: a hiba jelzése sikertelen: $sendError');
        }
      }
      status('EasyShare-hiba: $error');
    } finally {
      await source?.close();
      _response = null;
      outgoing = null;
      _changed();
    }
  }

  Future<Map<String, dynamic>> _wait() async {
    if (_answers.isEmpty && _remoteError == null) {
      final response = Completer<void>();
      _response = response;
      try {
        await response.future.timeout(const Duration(seconds: 120));
      } finally {
        if (_response == response) _response = null;
      }
    }
    if (_answers.isNotEmpty) return _answers.removeAt(0);
    throw StateError(_remoteError ?? 'A fájlátvitel megszakadt.');
  }

  Future<void> handle(Map<String, dynamic> data) async {
    final id = data['id'];
    final type = data['type'];
    if (id is! String || id.isEmpty || id.length > 64) throw const FormatException('Érvénytelen fájlazonosító');
    if (type == 'easy_offer') {
      final filename = data['name'];
      final size = data['size'];
      if (filename is! String || filename.isEmpty || filename.length > 255 ||
          filename.contains(RegExp(r'[/\\\x00-\x1f]')) || size is! int || size < 0 || size > sendLimit) {
        throw const FormatException('Érvénytelen fájlajánlat');
      }
      if (size > receiveLimit || busy) {
        await peer.sendData({'type': 'easy_reject', 'id': id,
          'error': size > receiveLimit ? 'Az Android fogadási korlát 50 MiB.' : 'A fogadó foglalt.'});
      } else {
        incoming = data;
        _armTimer();
        status('EasyShare: ${peer.name} fájlt küldene: $filename ($size bájt)');
      }
    } else if (outgoing == id && const {'easy_accept', 'easy_reject', 'easy_ack', 'easy_complete', 'easy_error'}.contains(type)) {
      if (_answers.isNotEmpty) throw const FormatException('Váratlan fájlátviteli válasz');
      _answers.add(data);
      if (type == 'easy_error') _remoteError = '${data['error'] ?? 'A fogadás megszakadt'}';
      if (_response != null && !_response!.isCompleted) _response!.complete();
    } else if (incoming?['id'] == id && type == 'easy_error') {
      _clearIncoming();
      status('EasyShare-hiba: ${data['error']}');
    } else if (incoming?['id'] == id && _buffer != null && type == 'easy_chunk') {
      final raw = data['data'];
      if (data['index'] != _index || raw is! String || raw.length > 10924) throw const FormatException('Érvénytelen fájlrészlet');
      final bytes = base64Decode(raw);
      if (bytes.isEmpty || bytes.length > chunkSize || _bytes + bytes.length > (incoming!['size'] as int)) {
        throw const FormatException('Érvénytelen fájlrészlet');
      }
      _buffer!.add(bytes);
      _bytes += bytes.length;
      _index++;
      _armTimer();
      if (_index % window == 0 || _bytes == incoming!['size']) {
        await peer.sendData({'type': 'easy_ack', 'id': id, 'index': _index});
      }
    } else if (incoming?['id'] == id && _buffer != null && type == 'easy_end') {
      if (data['index'] != _index || _bytes != incoming!['size']) throw const FormatException('Hiányos fájl');
      final bytes = _buffer!.takeBytes();
      final filename = incoming!['name'] as String;
      _timer?.cancel();
      try {
        final saved = await FilePicker.platform.saveFile(fileName: filename, bytes: bytes);
        if (saved == null) throw StateError('A mentést megszakítottad.');
        await peer.sendData({'type': 'easy_complete', 'id': id});
        status('EasyShare: fájl mentve: $filename');
      } catch (error) {
        if (peer.open) await peer.sendData({'type': 'easy_error', 'id': id, 'error': '$error'});
        status('EasyShare mentési hiba: $error');
      } finally {
        _clearIncoming();
      }
    } else if (type == 'easy_error') {
      status('EasyShare-hiba: ${data['error']}');
    } else {
      throw const FormatException('Váratlan fájlátviteli üzenet');
    }
    _changed();
  }

  Future<void> answer(bool accept) async {
    final offer = incoming;
    if (!awaitingApproval || offer == null) throw StateError('Nincs függő fájlajánlat.');
    if (accept) {
      _buffer = BytesBuilder(copy: false);
      _bytes = _index = 0;
      _armTimer();
    } else {
      _clearIncoming();
    }
    await peer.sendData({'type': accept ? 'easy_accept' : 'easy_reject', 'id': offer['id']});
    status(accept ? 'EasyShare: fájl fogadása...' : 'EasyShare: fájl elutasítva.');
    _changed();
  }

  void _armTimer() {
    _timer?.cancel();
    _timer = Timer(const Duration(seconds: 120), () async {
      final id = incoming?['id'];
      _clearIncoming();
      try {
        if (id is String && peer.open) await peer.sendData({'type': 'easy_error', 'id': id, 'error': 'Időtúllépés'});
      } catch (error) {
        status('EasyShare: a hiba jelzése sikertelen: $error');
      }
      status('EasyShare: a fogadás időtúllépés miatt megszakadt.');
      _changed();
    });
  }

  void _clearIncoming() {
    _timer?.cancel();
    incoming = null;
    _buffer = null;
  }

  void close() {
    _closed = true;
    peer.removeListener(_peerChanged);
    _clearIncoming();
    if (_response != null && !_response!.isCompleted) {
      _remoteError = 'A fájlátvitel megszakadt.';
      _response!.complete();
    }
    dispose();
  }
}
