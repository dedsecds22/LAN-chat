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
  RawDatagramSocket? _socket;
  StreamSubscription<RawSocketEvent>? _subscription;
  Timer? _timer;
  bool _starting = false;
  int _generation = 0;

  BridgeDiscovery({
    required this.onBridge,
    required this.onError,
    this.shouldQuery,
    this.listenPort = clientPort,
    this.queryPort = bridgePort,
    this.interval = const Duration(seconds: 5),
  });

  int? get localPort => _socket?.port;

  Future<void> start() async {
    if (_socket != null || _starting) throw StateError('A hídkeresés már fut.');
    _starting = true;
    final generation = _generation;
    try {
      final socket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, listenPort);
      if (generation != _generation) {
        socket.close();
        throw StateError('A hídkeresés indítását megszakították.');
      }
      _socket = socket;
      socket.broadcastEnabled = true;
      _subscription = socket.listen((event) {
        if (event != RawSocketEvent.read) return;
        Datagram? packet;
        while ((packet = socket.receive()) != null) {
          final bridge = parseAnnouncement(packet!);
          if (bridge != null) onBridge(bridge);
        }
      }, onError: onError);
      void announce() {
        if (shouldQuery != null && !shouldQuery!()) return;
        try {
          final bytes = utf8.encode(query);
          if (socket.send(bytes, InternetAddress('255.255.255.255'), queryPort) != bytes.length) {
            throw const SocketException('A hídkereső csomagot nem sikerült elküldeni.');
          }
        } on SocketException catch (error) {
          onError(error);
        }
      }
      announce();
      _timer = Timer.periodic(interval, (_) => announce());
    } catch (_) {
      await close();
      rethrow;
    } finally {
      _starting = false;
    }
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
    _timer?.cancel();
    _timer = null;
    await _subscription?.cancel();
    _subscription = null;
    _socket?.close();
    _socket = null;
  }
}
