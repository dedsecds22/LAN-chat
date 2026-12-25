import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'document_stream.dart';
import 'peer_session.dart';

class EasyShare extends ChangeNotifier {
  static const int receiveLimit = 10 * 1024 * 1024 * 1024;
  static const int sendLimit = 10 * 1024 * 1024 * 1024;
  static const int chunkSize = 8192;
  static const int window = 32;
  final PeerSession peer;
  final void Function(String) status;
  final DocumentStreams documents;
  Map<String, dynamic>? incoming;
  String? outgoing;
  String? _destination;
  bool _choosingDestination = false;
  int _bytes = 0;
  int _index = 0;
  int _sequence = 0;
  final List<Map<String, dynamic>> _answers = [];
  Completer<void>? _response;
  String? _remoteError;
  Timer? _timer;
  DateTime? _lastProgress;
  bool _closed = false;

  EasyShare(this.peer, this.status, {DocumentStreams? documents})
      : documents = documents ?? DocumentStreams() {
    peer.addListener(_peerChanged);
  }

  bool get busy => incoming != null || outgoing != null;
  bool get awaitingApproval => incoming != null && _destination == null && !_choosingDestination;

  void _peerChanged() {
    if (!peer.open && busy) {
      unawaited(_clearIncoming());
      if (_response != null && !_response!.isCompleted) _response!.complete();
      _remoteError = 'A kapcsolat megszakadt.';
      status('EasyShare: a kapcsolat megszakadt.');
      _changed();
    }
  }

  void _changed() { if (!_closed) notifyListeners(); }

  void _progress(String direction, int bytes, int total) {
    final now = DateTime.now();
    if (_lastProgress == null || now.difference(_lastProgress!).inSeconds >= 1 || bytes == total) {
      _lastProgress = now;
      status('EasyShare $direction: $bytes/$total bájt');
    }
  }

  Future<void> chooseAndSend() async {
    if (!peer.open || busy) throw StateError('A fájlátvitel nem indítható.');
    final file = await documents.pickSource();
    if (file == null) return;
    if (file.size < 0 || file.size > sendLimit || _closed || !peer.open || busy) {
      await documents.closeSource(file.id);
      throw StateError(file.size < 0 || file.size > sendLimit
          ? 'A küldési korlát 10 GiB.'
          : 'A kapcsolat vagy az átviteli állapot megváltozott.');
    }
    final id = 'easy-${DateTime.now().microsecondsSinceEpoch}-${++_sequence}';
    outgoing = id;
    _remoteError = null;
    _answers.clear();
    _lastProgress = null;
    _changed();
    try {
      await peer.sendData({'type': 'easy_offer', 'id': id, 'name': file.name, 'size': file.size});
      status('EasyShare: várakozás a partnerre: ${file.name}');
      var answer = await _wait();
      if (answer['type'] == 'easy_reject' || answer['type'] == 'easy_error') {
        status('EasyShare: ${answer['error'] ?? 'a partner elutasította a fájlt.'}');
        return;
      }
      if (answer['type'] != 'easy_accept') throw const FormatException('Váratlan válasz');
      var offset = 0;
      var index = 0;
      while (offset < file.size) {
        for (var i = 0; i < window && offset < file.size; i++) {
          if (_remoteError != null) throw StateError(_remoteError!);
          final bytes = await documents.read(file.id, chunkSize);
          if (bytes.isEmpty || offset + bytes.length > file.size) throw StateError('A fájl mérete megváltozott.');
          await peer.sendData({'type': 'easy_chunk', 'id': id, 'index': index++, 'data': base64Encode(bytes)});
          offset += bytes.length;
        }
        answer = await _wait();
        if (answer['type'] == 'easy_error') throw StateError('${answer['error']}');
        if (answer['type'] != 'easy_ack' || answer['index'] != index) throw const FormatException('Hibás fájl-visszaigazolás');
        _progress('küldés', offset, file.size);
      }
      if ((await documents.read(file.id, 1)).isNotEmpty) {
        throw StateError('A fájl mérete megváltozott.');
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
      try {
        await documents.closeSource(file.id);
      } finally {
        _response = null;
        outgoing = null;
        _changed();
      }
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
          filename.contains(RegExp(r'[/\\\x00-\x1f]')) || size is! int || size < 0) {
        throw const FormatException('Érvénytelen fájlajánlat');
      }
      if (size > receiveLimit || busy) {
        await peer.sendData({'type': 'easy_reject', 'id': id,
          'error': size > receiveLimit ? 'Az Android fogadási korlát 10 GiB.' : 'A fogadó foglalt.'});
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
      await _clearIncoming();
      status('EasyShare-hiba: ${data['error']}');
    } else if (incoming?['id'] == id && _destination != null && type == 'easy_chunk') {
      final raw = data['data'];
      if (data['index'] != _index || raw is! String || raw.length > 10924) throw const FormatException('Érvénytelen fájlrészlet');
      final bytes = base64Decode(raw);
      if (bytes.isEmpty || bytes.length > chunkSize || _bytes + bytes.length > (incoming!['size'] as int)) {
        throw const FormatException('Érvénytelen fájlrészlet');
      }
      final destination = _destination!;
      try {
        await documents.write(destination, bytes);
      } catch (error) {
        await _failIncoming(id, 'Írási hiba: $error');
        return;
      }
      if (incoming?['id'] != id || _destination != destination) return;
      _bytes += bytes.length;
      _index++;
      _progress('fogadás', _bytes, incoming!['size'] as int);
      _armTimer();
      if (_index % window == 0 || _bytes == incoming!['size']) {
        await peer.sendData({'type': 'easy_ack', 'id': id, 'index': _index});
      }
    } else if (incoming?['id'] == id && _destination != null && type == 'easy_end') {
      if (data['index'] != _index || _bytes != incoming!['size']) throw const FormatException('Hiányos fájl');
      final filename = incoming!['name'] as String;
      _timer?.cancel();
      try {
        final destination = _destination!;
        await documents.closeDestination(destination);
        if (incoming?['id'] != id || _destination != destination) return;
        _destination = null;
        await peer.sendData({'type': 'easy_complete', 'id': id});
        status('EasyShare: fájl mentve: $filename');
      } catch (error) {
        await _failIncoming(id, 'Mentési hiba: $error');
      } finally {
        await _clearIncoming();
      }
    } else if (type == 'easy_error') {
      status('EasyShare-hiba: ${data['error']}');
    } else {
      throw const FormatException('Váratlan fájlátviteli üzenet');
    }
    if (type != 'easy_chunk' && type != 'easy_ack') _changed();
  }

  Future<void> answer(bool accept) async {
    final offer = incoming;
    if (!awaitingApproval || offer == null) throw StateError('Nincs függő fájlajánlat.');
    if (accept) {
      _choosingDestination = true;
      _changed();
      String? destination;
      try {
        destination = await documents.pickDestination(offer['name'] as String);
        if (_closed || incoming != offer || !peer.open) {
          if (destination != null) {
            await documents.closeDestination(destination);
            status('EasyShare: a részleges célfájl megmaradhatott.');
          }
          return;
        }
        if (destination == null) {
          await peer.sendData({'type': 'easy_reject', 'id': offer['id']});
          await _clearIncoming();
          status('EasyShare: a mentést megszakítottad.');
          return;
        }
        _destination = destination;
        _bytes = _index = 0;
        _lastProgress = null;
        _armTimer();
        await peer.sendData({'type': 'easy_accept', 'id': offer['id']});
      } catch (error) {
        await _failIncoming(offer['id'] as String, 'Mentési hely nem nyitható meg: $error');
        rethrow;
      } finally {
        _choosingDestination = false;
        _changed();
      }
    } else {
      await peer.sendData({'type': 'easy_reject', 'id': offer['id']});
      await _clearIncoming();
    }
    status(accept ? 'EasyShare: fájl fogadása...' : 'EasyShare: fájl elutasítva.');
    _changed();
  }

  void _armTimer() {
    _timer?.cancel();
    _timer = Timer(const Duration(seconds: 120), () async {
      final id = incoming?['id'];
      await _clearIncoming();
      try {
        if (id is String && peer.open) await peer.sendData({'type': 'easy_error', 'id': id, 'error': 'Időtúllépés'});
      } catch (error) {
        status('EasyShare: a hiba jelzése sikertelen: $error');
      }
      status('EasyShare: a fogadás időtúllépés miatt megszakadt. Részleges fájl megmaradhatott.');
      _changed();
    });
  }

  Future<void> _failIncoming(String id, String error) async {
    try {
      if (peer.open) {
        await peer.sendData({'type': 'easy_error', 'id': id,
          'error': 'A fogadás sikertelen; részletek a fogadó eszközön.'});
      }
    } catch (sendError) {
      status('EasyShare: a hiba jelzése sikertelen: $sendError');
    }
    status('EasyShare-hiba: $error. A részleges fájl megmaradhatott.');
    await _clearIncoming();
    _changed();
  }

  Future<void> _clearIncoming() async {
    _timer?.cancel();
    incoming = null;
    final destination = _destination;
    _destination = null;
    if (destination != null) {
      try {
        await documents.closeDestination(destination);
        status('EasyShare: a részleges célfájl megmaradhatott.');
      } catch (error) {
        status('EasyShare: a részleges célfájl lezárása sikertelen: $error');
      }
    }
  }

  void close() {
    _closed = true;
    peer.removeListener(_peerChanged);
    unawaited(_clearIncoming());
    if (_response != null && !_response!.isCompleted) {
      _remoteError = 'A fájlátvitel megszakadt.';
      _response!.complete();
    }
    dispose();
  }
}
