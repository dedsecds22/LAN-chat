import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_webrtc/flutter_webrtc.dart';

typedef PeerSignal = void Function(String kind, String peer, Map<String, dynamic> data);

String verificationCode(String local, String remote) {
  String fingerprint(String sdp) {
    final pattern = RegExp(r'^a=fingerprint:sha-256 ([0-9a-fA-F:]+)\r?$',
        multiLine: true, caseSensitive: false);
    final values = pattern.allMatches(sdp).map((match) =>
        match.group(1)!.replaceAll(':', '').toLowerCase()).toSet();
    if (values.length != 1 || !RegExp(r'^[0-9a-f]{64}$').hasMatch(values.single)) {
      throw const FormatException('Érvénytelen WebRTC tanúsítvány-ujjlenyomat');
    }
    return values.single;
  }
  final values = [fingerprint(local), fingerprint(remote)]..sort();
  final hash = sha256.convert(utf8.encode(values.join(':'))).toString().substring(0, 16).toUpperCase();
  return '${hash.substring(0, 4)}-${hash.substring(4, 8)}-${hash.substring(8, 12)}-${hash.substring(12, 16)}';
}

class PeerSession extends ChangeNotifier {
  final String id;
  final String name;
  final bool remoteWindows;
  final PeerSignal signal;
  final void Function(String) onStatus;
  final void Function(String) onMessage;
  Future<void> Function(Map<String, dynamic>)? onExtra;
  RTCPeerConnection? connection;
  RTCDataChannel? channel;
  String? code;
  bool localApproved = false;
  bool remoteApproved = false;
  bool controlRequested = false;
  bool controlGranted = false;
  bool screenRequested = false;
  bool screenGranted = false;
  bool _starting = false;
  int _generation = 0;
  int _sequence = 0;
  Timer? _timer;
  final Map<String, Timer> _pending = {};
  Future<void> _messages = Future.value();
  bool _disposed = false;

  PeerSession(this.id, this.name, this.remoteWindows, this.signal, this.onStatus, this.onMessage);

  bool get open => channel?.state == RTCDataChannelState.RTCDataChannelOpen;
  bool get ready => open && localApproved && remoteApproved;
  bool get connecting => _starting || connection != null;

  Future<RTCPeerConnection> _create(int generation) async {
    final pc = await createPeerConnection({'iceServers': []});
    if (generation != _generation) {
      await pc.close();
      throw StateError('A kapcsolat megszakadt.');
    }
    connection = pc;
    _timer = Timer(const Duration(seconds: 30), () {
      if (connection == pc && !open) unawaited(reset('A kapcsolatépítés időtúllépés miatt sikertelen.'));
    });
    pc.onDataChannel = (candidate) {
      if (connection != pc || channel != null) {
        unawaited(candidate.close());
      } else {
        _attach(candidate);
      }
    };
    pc.onConnectionState = (state) {
      if (connection == pc && (state == RTCPeerConnectionState.RTCPeerConnectionStateFailed ||
          state == RTCPeerConnectionState.RTCPeerConnectionStateClosed)) {
        unawaited(reset('A közvetlen kapcsolat megszakadt.'));
      }
    };
    return pc;
  }

  Future<String> _localDescription(RTCPeerConnection pc, bool offer) async {
    final gathered = Completer<void>();
    pc.onIceGatheringState = (state) {
      if (state == RTCIceGatheringState.RTCIceGatheringStateComplete && !gathered.isCompleted) {
        gathered.complete();
      }
    };
    final desc = offer ? await pc.createOffer() : await pc.createAnswer();
    await pc.setLocalDescription(desc);
    if (await pc.getIceGatheringState() != RTCIceGatheringState.RTCIceGatheringStateComplete) {
      await gathered.future.timeout(const Duration(seconds: 15));
    }
    final sdp = (await pc.getLocalDescription())?.sdp;
    if (sdp == null) throw StateError('Hiányzó helyi kapcsolatleírás.');
    return sdp;
  }

  Future<void> _updateCode(RTCPeerConnection pc) async {
    final local = (await pc.getLocalDescription())?.sdp;
    final remote = (await pc.getRemoteDescription())?.sdp;
    if (local == null || remote == null) throw StateError('Hiányzó kapcsolatleírás.');
    code = verificationCode(local, remote);
    onStatus('Hasonlítsátok össze az ellenőrzőkódot másik csatornán.');
    _changed();
  }

  Future<void> connect() async {
    if (connecting) throw StateError('A kapcsolat már épül vagy aktív.');
    _starting = true;
    final generation = ++_generation;
    _changed();
    try {
      final pc = await _create(generation);
      _attach(await pc.createDataChannel('chat', RTCDataChannelInit()));
      final sdp = await _localDescription(pc, true);
      if (generation == _generation) signal('offer', id, {'sdp': sdp});
    } catch (error) {
      if (generation == _generation) await reset('Kapcsolódási hiba: $error');
    } finally {
      if (generation == _generation) {
        _starting = false;
        _changed();
      }
    }
  }

  Future<void> handleSignal(String kind, Map<String, dynamic> data) async {
    if (kind == 'reject') {
      await reset('A partner elutasította a kapcsolatot.');
      return;
    }
    if (kind == 'offer') {
      if (connecting) {
        signal('reject', id, {});
        return;
      }
      _starting = true;
      final generation = ++_generation;
      _changed();
      try {
        if (data['sdp'] is! String) throw const FormatException('Hiányzó ajánlat');
        final pc = await _create(generation);
        await pc.setRemoteDescription(RTCSessionDescription(data['sdp'] as String, 'offer'));
        final sdp = await _localDescription(pc, false);
        if (generation != _generation) return;
        await _updateCode(pc);
        signal('answer', id, {'sdp': sdp});
      } catch (error) {
        if (generation == _generation) await reset('Kapcsolódási hiba: $error');
      } finally {
        if (generation == _generation) {
          _starting = false;
          _changed();
        }
      }
    } else if (kind == 'answer' && connection != null) {
      final generation = _generation;
      try {
        if (data['sdp'] is! String) throw const FormatException('Hiányzó válasz');
        final pc = connection!;
        await pc.setRemoteDescription(RTCSessionDescription(data['sdp'] as String, 'answer'));
        if (generation == _generation) await _updateCode(pc);
      } catch (error) {
        if (generation == _generation) await reset('Kapcsolódási hiba: $error');
      }
    }
  }

  void _attach(RTCDataChannel value) {
    channel = value;
    value.onDataChannelState = (state) {
      if (channel != value) return;
      if (state == RTCDataChannelState.RTCDataChannelOpen) {
        _timer?.cancel();
        _timer = null;
        _changed();
      } else if (state == RTCDataChannelState.RTCDataChannelClosed) {
        unawaited(reset('A közvetlen kapcsolat lezárult.'));
      }
    };
    value.onMessage = (event) {
      _messages = _messages.then((_) async {
        if (channel != value) return;
        if (event.isBinary || event.text.length > 16000) throw const FormatException('Érvénytelen adat');
        final data = jsonDecode(event.text);
        if (data is! Map<String, dynamic>) throw const FormatException('Érvénytelen üzenet');
        await _receive(data);
      }).catchError((Object error, StackTrace stack) async {
        debugPrint('WebRTC message error: $error\n$stack');
        if (channel == value) await reset('Hibás üzenet: $error');
      });
    };
    if (open) {
      _timer?.cancel();
      _timer = null;
    }
    _changed();
  }

  Future<void> sendData(Map<String, dynamic> data) async {
    if (!open) throw StateError('Az adatcsatorna nem érhető el.');
    await channel!.send(RTCDataChannelMessage(jsonEncode(data)));
  }

  Future<void> _receive(Map<String, dynamic> data) async {
    final type = data['type'];
    if (type == 'approved') {
      remoteApproved = true;
      onStatus(ready ? 'Mindkét fél jóváhagyta a kapcsolatot.' : 'A partner jóváhagyta.');
    } else if (type == 'chat' && ready && data['text'] is String && data['id'] is String &&
        (data['text'] as String).length <= 4096) {
      onMessage('$name: ${data['text']}');
      await sendData({'type': 'ack', 'id': data['id']});
    } else if (type == 'ack' && ready && data['id'] is String && _pending.containsKey(data['id'])) {
      _pending.remove(data['id'])?.cancel();
      onStatus('Üzenet kézbesítve.');
    } else if (type == 'control_request' && ready) {
      await sendData({'type': 'control_denied'});
    } else if (type == 'screenshot_permission_request' && ready) {
      await sendData({'type': 'screenshot_permission_denied'});
    } else if (type == 'control_granted' && ready && controlRequested) {
      controlRequested = false;
      controlGranted = true;
      onStatus('A Windows-partner engedélyezte a vezérlést.');
    } else if (type == 'control_denied' && ready && controlRequested) {
      controlRequested = false;
      onStatus('A Windows-partner elutasította a vezérlést.');
    } else if (type == 'control_revoked' && ready && controlGranted) {
      controlGranted = false;
      onStatus('A Windows-partner visszavonta a vezérlést.');
    } else if (type == 'control_result' && ready && data['ok'] is bool) {
      onStatus(data['ok'] == true ? 'Billentyűkombináció végrehajtva.' : 'Billentyűküldés sikertelen: ${data['error']}');
    } else if (type is String && onExtra != null &&
        (type.startsWith('easy_') || (ready && type.startsWith('screenshot_')))) {
      await onExtra!(data);
      if (type == 'easy_chunk' || type == 'easy_ack') return;
    } else {
      throw const FormatException('Nem engedélyezett üzenet');
    }
    _changed();
  }

  Future<void> approve() async {
    if (code == null || !open || localApproved) throw StateError('A kapcsolat még nem hagyható jóvá.');
    localApproved = true;
    try {
      await sendData({'type': 'approved'});
    } catch (_) {
      localApproved = false;
      rethrow;
    }
    onStatus(ready ? 'Mindkét fél jóváhagyta a kapcsolatot.' : 'Várakozás a partnerre...');
    _changed();
  }

  Future<void> sendChat(String text) async {
    if (!ready || text.trim().isEmpty || text.length > 4096) throw StateError('Az üzenet nem küldhető.');
    final messageId = '${++_sequence}';
    _pending[messageId] = Timer(const Duration(seconds: 15), () {
      _pending.remove(messageId);
      onStatus('Nincs kézbesítési visszaigazolás.');
    });
    try {
      await sendData({'type': 'chat', 'id': messageId, 'text': text});
    } catch (_) {
      _pending.remove(messageId)?.cancel();
      rethrow;
    }
    onMessage('Te: $text');
  }

  Future<void> requestControl() async {
    if (!ready || !remoteWindows || controlRequested || controlGranted) throw StateError('Vezérlés nem kérhető.');
    controlRequested = true;
    try {
      await sendData({'type': 'control_request'});
    } catch (_) {
      controlRequested = false;
      rethrow;
    }
    _changed();
  }

  Future<void> sendKeys(String input) async {
    final keys = input.toLowerCase().replaceAll('+', ' ').split(RegExp(r'\s+')).where((x) => x.isNotEmpty).toList();
    if (!ready || !controlGranted || keys.isEmpty || keys.length > 5 || keys.any((x) => x.length > 24)) {
      throw StateError('Adj meg 1–5 engedélyezett billentyűt.');
    }
    await sendData({'type': 'control_keys', 'id': 'control-${++_sequence}', 'keys': keys});
  }

  Future<void> reject() async {
    signal('reject', id, {});
    await reset('Kapcsolat lezárva.');
  }

  Future<void> reset(String reason) async {
    _generation++;
    _starting = false;
    _timer?.cancel();
    _timer = null;
    for (final timer in _pending.values) { timer.cancel(); }
    _pending.clear();
    final oldChannel = channel;
    final oldConnection = connection;
    channel = null;
    connection = null;
    code = null;
    localApproved = remoteApproved = controlRequested = controlGranted = false;
    screenRequested = screenGranted = false;
    if (oldChannel != null) await oldChannel.close();
    if (oldConnection != null) await oldConnection.close();
    if (!_disposed) {
      onStatus(reason);
      _changed();
    }
  }

  void _changed() {
    if (!_disposed) notifyListeners();
  }

  Future<void> close() async {
    _disposed = true;
    await reset('Leállítás');
    dispose();
  }
}
