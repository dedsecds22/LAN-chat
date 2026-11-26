import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/foundation.dart';

import 'peer_session.dart';

class ScreenshotClient extends ChangeNotifier {
  final PeerSession peer;
  final void Function(String) status;
  String? _id;
  int? _size;
  int _index = 0;
  int _received = 0;
  int _sequence = 0;
  BytesBuilder _buffer = BytesBuilder(copy: false);
  Timer? _timer;
  Uint8List? image;
  bool _closed = false;

  ScreenshotClient(this.peer, this.status) { peer.addListener(_peerChanged); }

  void _peerChanged() {
    if (!peer.open) _clear();
  }

  Future<void> requestPermission() async {
    if (!peer.ready || !peer.remoteWindows || peer.screenRequested || peer.screenGranted) {
      throw StateError('A képernyőkép-engedély nem kérhető.');
    }
    peer.screenRequested = true;
    try {
      await peer.sendData({'type': 'screenshot_permission_request'});
    } catch (_) {
      peer.screenRequested = false;
      rethrow;
    }
    status('Várakozás a képernyőkép-engedélyre.');
    _changed();
  }

  Future<void> capture() async {
    if (!peer.ready || !peer.screenGranted || _id != null) throw StateError('A képernyőkép nem kérhető.');
    _id = 'screen-${++_sequence}';
    _timer = Timer(const Duration(seconds: 45), () {
      _clear();
      status('A képernyőkép-kérés időtúllépés miatt sikertelen.');
      _changed();
    });
    try {
      await peer.sendData({'type': 'screenshot_capture', 'id': _id});
      status('Képernyőkép kérése...');
    } catch (_) {
      _clear();
      rethrow;
    }
  }

  Future<void> handle(Map<String, dynamic> data) async {
    final type = data['type'];
    if (type == 'screenshot_permission_request') {
      await peer.sendData({'type': 'screenshot_permission_denied'});
    } else if ((type == 'screenshot_permission_granted' || type == 'screenshot_permission_denied') && peer.screenRequested) {
      peer.screenRequested = false;
      peer.screenGranted = type == 'screenshot_permission_granted';
      status(peer.screenGranted ? 'A partner engedélyezte a képernyőképet.' : 'A partner elutasította a képernyőképet.');
    } else if (type == 'screenshot_permission_revoked' && peer.screenGranted) {
      peer.screenGranted = false;
      _clear();
      status('A partner visszavonta a képernyőkép-engedélyt.');
    } else if (const {'screenshot_begin', 'screenshot_chunk', 'screenshot_end', 'screenshot_error'}.contains(type) &&
        _id != null && data['id'] == _id) {
      if (type == 'screenshot_error') {
        _clear();
        status('Képernyőkép-hiba: ${data['error']}');
      } else if (type == 'screenshot_begin') {
        final size = data['size'];
        if (_size != null || size is! int || size < 1 || size > 8388608) throw const FormatException('Érvénytelen képernyőképméret');
        _size = size;
      } else if (type == 'screenshot_chunk') {
        final raw = data['data'];
        if (_size == null || data['index'] != _index || raw is! String || raw.length > 10924) {
          throw const FormatException('Érvénytelen képernyőképrészlet');
        }
        final bytes = base64Decode(raw);
        if (bytes.isEmpty || bytes.length > 8192 || _received + bytes.length > _size!) {
          throw const FormatException('Érvénytelen képernyőképrészlet');
        }
        _buffer.add(bytes);
        _received += bytes.length;
        _index++;
      } else {
        if (_size == null || _received != _size) throw const FormatException('Hiányos képernyőkép');
        final bytes = _buffer.takeBytes();
        _validateJpeg(bytes);
        _clear();
        image = bytes;
        status('Képernyőkép megérkezett.');
      }
    } else {
      throw const FormatException('Váratlan képernyőkép-üzenet');
    }
    _changed();
  }

  void _validateJpeg(Uint8List bytes) {
    if (bytes.length < 4 || bytes[0] != 0xff || bytes[1] != 0xd8) throw const FormatException('Érvénytelen JPEG');
    var offset = 2;
    while (offset + 3 < bytes.length) {
      if (bytes[offset++] != 0xff) break;
      while (offset < bytes.length && bytes[offset] == 0xff) { offset++; }
      if (offset >= bytes.length) break;
      final marker = bytes[offset++];
      if (marker == 0xda || marker == 0xd9) break;
      if (marker == 0x01 || (marker >= 0xd0 && marker <= 0xd7)) continue;
      if (offset + 1 >= bytes.length) break;
      final length = (bytes[offset] << 8) | bytes[offset + 1];
      if (length < 2 || offset + length > bytes.length) break;
      if ((marker >= 0xc0 && marker <= 0xc3) || (marker >= 0xc5 && marker <= 0xc7) ||
          (marker >= 0xc9 && marker <= 0xcb) || (marker >= 0xcd && marker <= 0xcf)) {
        if (length < 8) break;
        final height = (bytes[offset + 3] << 8) | bytes[offset + 4];
        final width = (bytes[offset + 5] << 8) | bytes[offset + 6];
        if (width > 0 && height > 0 && width * height <= 40000000) return;
        break;
      }
      offset += length;
    }
    throw const FormatException('Érvénytelen vagy túl nagy JPEG');
  }

  void _clear() {
    _timer?.cancel();
    _id = null;
    _size = null;
    _index = _received = 0;
    _buffer = BytesBuilder(copy: false);
  }

  void _changed() { if (!_closed) notifyListeners(); }
  void close() {
    _closed = true;
    peer.removeListener(_peerChanged);
    _clear();
    dispose();
  }
}
