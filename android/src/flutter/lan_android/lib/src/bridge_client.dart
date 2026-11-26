import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'bridge_discovery.dart';

class BridgeClient extends ChangeNotifier {
  final String name;
  final void Function(Map<String, dynamic>) onSignal;
  final void Function(String) onStatus;
  final Map<String, String> peers = {};
  final Map<String, String> platforms = {};
  late final BridgeDiscovery discovery;
  WebSocket? _socket;
  String? selfId;
  bool _connecting = false;
  bool _closed = false;
  int _generation = 0;
  DateTime _nextAttempt = DateTime.fromMillisecondsSinceEpoch(0);

  BridgeClient(this.name, this.onSignal, this.onStatus) {
    discovery = BridgeDiscovery(onBridge: _found,
        shouldQuery: () => _socket == null && !_connecting,
        onError: (error) => onStatus('Hídkeresési hiba: $error'));
  }

  bool get connected => selfId != null && _socket?.readyState == WebSocket.open;

  Future<void> start() => discovery.start();

  void _found(BridgeAddress address) {
    if (_closed || _connecting || _socket != null || DateTime.now().isBefore(_nextAttempt)) return;
    unawaited(connect(address.address.address, address.port));
  }

  Future<void> connect(String host, int port) async {
    if (_closed || _connecting || _socket != null) {
      throw StateError('A hídkeresés már kapcsolódik.');
    }
    _connecting = true;
    final generation = _generation;
    final origin = 'http://$host:$port';
    try {
      final socket = await WebSocket.connect('ws://$host:$port/signal',
          headers: {'Origin': origin}).timeout(const Duration(seconds: 10));
      if (_closed || generation != _generation) {
        await socket.close();
        return;
      }
      _socket = socket;
      socket.add(jsonEncode({'type': 'register', 'name': name}));
      onStatus('Kapcsolódás a hídhoz...');
      socket.listen((event) {
        if (event is! String || event.length > 65536) {
          onStatus('Érvénytelen jelzés érkezett.');
          return;
        }
        try {
          final value = jsonDecode(event);
          if (value is! Map<String, dynamic>) throw const FormatException('Érvénytelen jelzés');
          _handle(value);
        } on FormatException catch (error) {
          onStatus('Jelzési hiba: $error');
        }
      }, onError: (Object error) {
        onStatus('A híd kapcsolata hibás: $error');
      }, onDone: () {
        if (_socket != socket) return;
        _socket = null;
        selfId = null;
        peers.clear();
        platforms.clear();
        _nextAttempt = DateTime.now().add(const Duration(seconds: 5));
        if (!_closed) {
          onStatus('A híd kapcsolata megszakadt; újrakeresés.');
          notifyListeners();
        }
      });
    } on SocketException catch (error) {
      if (!_closed) onStatus('A híd nem érhető el: $error');
      _nextAttempt = DateTime.now().add(const Duration(seconds: 5));
    } on WebSocketException catch (error) {
      if (!_closed) onStatus('A híd nem érhető el: $error');
      _nextAttempt = DateTime.now().add(const Duration(seconds: 5));
    } on TimeoutException catch (error) {
      if (!_closed) onStatus('A híd kapcsolódása időtúllépés: $error');
      _nextAttempt = DateTime.now().add(const Duration(seconds: 5));
    } finally {
      _connecting = false;
    }
  }

  void _handle(Map<String, dynamic> value) {
    if (value['type'] == 'registered' && value['id'] is String) {
      selfId = value['id'] as String;
      onStatus('Csatlakozva a hídhoz.');
      notifyListeners();
    } else if (value['type'] == 'peers' && value['peers'] is List) {
      peers.clear();
      platforms.clear();
      for (final item in value['peers'] as List) {
        if (item is Map && item['id'] is String && item['name'] is String &&
            item['id'] != selfId) {
          peers[item['id'] as String] = item['name'] as String;
          if (item['platform'] is String) {
            platforms[item['id'] as String] = item['platform'] as String;
          }
        }
      }
      notifyListeners();
    } else {
      onSignal(value);
    }
  }

  void send(Map<String, dynamic> value) {
    if (!connected) throw StateError('A híd nem érhető el.');
    _socket!.add(jsonEncode(value));
  }

  Future<void> close() async {
    _closed = true;
    _generation++;
    await discovery.close();
    final socket = _socket;
    _socket = null;
    selfId = null;
    await socket?.close();
  }
}
