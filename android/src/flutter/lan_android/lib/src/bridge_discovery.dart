import 'dart:async';
import 'dart:convert';
import 'dart:io';

class BridgeAddress {
  final InternetAddress address;
  final int port;
  const BridgeAddress(this.address, this.port);
}

class BridgeDiscovery {
  static const int bridgePort = 1237;
  static const int clientPort = 1236;
  static const String query = '{"protocol":"lan-chat-bridge","type":"query","version":1}';

  final void Function(BridgeAddress) onBridge;
  final void Function(Object) onError;
  final bool Function()? shouldQuery;
  final int listenPort;
  final int queryPort;
  final Duration interval;
  final Future<RawDatagramSocket> Function(InternetAddress, int) _bind;
  RawDatagramSocket? _socket;
  StreamSubscription<RawSocketEvent>? _subscription;
  Timer? _timer;
  Timer? _retry;
  bool _active = false;
  int _generation = 0;

  BridgeDiscovery({
    required this.onBridge,
    required this.onError,
    this.shouldQuery,
    this.listenPort = clientPort,
    this.queryPort = bridgePort,
    this.interval = const Duration(seconds: 5),
    Future<RawDatagramSocket> Function(InternetAddress, int)? bind,
  }) : _bind = bind ?? RawDatagramSocket.bind;

  int? get localPort => _socket?.port;

  Future<void> start() async {
    if (_active) throw StateError('A hídkeresés már fut.');
    _active = true;
    final generation = _generation;
    try {
      await _open(generation);
    } catch (_) {
      if (generation == _generation) await close();
      rethrow;
    }
  }

  Future<void> _open(int generation) async {
    final socket = await _bind(InternetAddress.anyIPv4, listenPort);
    if (generation != _generation) {
      socket.close();
      throw StateError('A hídkeresés indítását megszakították.');
    }
    try {
      _socket = socket;
      socket.broadcastEnabled = true;
      _subscription = socket.listen((event) {
        if (event != RawSocketEvent.read) return;
        Datagram? packet;
        while ((packet = socket.receive()) != null) {
          final bridge = parseAnnouncement(packet!);
          if (bridge != null) onBridge(bridge);
        }
      }, onError: (Object error) {
        if (_socket != socket || generation != _generation) return;
        onError(error);
        _recover(socket, generation);
      }, onDone: () {
        if (_socket != socket || generation != _generation) return;
        onError(const SocketException('A hídkereső foglalat lezárult; újraindítás.'));
        _recover(socket, generation);
      });
      void announce() {
        if (shouldQuery != null && !shouldQuery!()) return;
        try {
          final bytes = utf8.encode(query);
          final sent = socket.send(bytes, InternetAddress('255.255.255.255'), queryPort);
          if (sent == 0) {
            onError(const SocketException('A hídkereső csomag átmenetileg nem küldhető; újrapróbálkozás.'));
          } else if (sent != bytes.length) {
            throw const SocketException('A hídkereső csomag küldése hiányos.');
          }
        } on SocketException catch (error) {
          onError(error);
          _recover(socket, generation);
        }
      }
      _timer = Timer.periodic(interval, (_) => announce());
      announce();
    } catch (_) {
      if (_socket == socket) {
        _socket = null;
        await _subscription?.cancel();
        _subscription = null;
      }
      socket.close();
      rethrow;
    }
  }

  void _recover(RawDatagramSocket socket, int generation) {
    _timer?.cancel();
    _timer = null;
    _socket = null;
    final subscription = _subscription;
    _subscription = null;
    if (subscription != null) unawaited(subscription.cancel());
    socket.close();
    _scheduleRetry(generation);
  }

  void _scheduleRetry(int generation) {
    if (!_active || generation != _generation || _retry != null) return;
    _retry = Timer(interval, () async {
      _retry = null;
      if (!_active || generation != _generation) return;
      try {
        await _open(generation);
      } catch (error) {
        if (!_active || generation != _generation) return;
        onError(error);
        _scheduleRetry(generation);
      }
    });
  }

  static BridgeAddress? parseAnnouncement(Datagram packet) {
    if (packet.data.length > 1024) return null;
    try {
      final value = jsonDecode(utf8.decode(packet.data));
      if (value is! Map ||
          value['protocol'] != 'lan-chat-bridge' ||
          value['type'] != 'bridge' ||
          value['version'] != 1 ||
          value['port'] is! int ||
          value['port'] < 1 ||
          value['port'] > 65535) {
        return null;
      }
      return BridgeAddress(packet.address, value['port'] as int);
    } on FormatException {
      return null;
    }
  }

  Future<void> close() async {
    _generation++;
    _active = false;
    _retry?.cancel();
    _retry = null;
    _timer?.cancel();
    _timer = null;
    await _subscription?.cancel();
    _subscription = null;
    _socket?.close();
    _socket = null;
  }
}
