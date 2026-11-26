import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:lan_android/src/bridge_discovery.dart';

void main() {
  test('validates announcements and uses the sender address', () {
    final ip = InternetAddress('192.168.1.5');
    Datagram packet(String value) => Datagram(Uint8List.fromList(utf8.encode(value)), ip, 1237);
    final bridge = BridgeDiscovery.parseAnnouncement(packet(
      '{"protocol":"lan-chat-bridge","type":"bridge","version":1,"port":8765}',
    ));
    expect(bridge?.address.address, ip.address);
    expect(bridge?.port, 8765);
    expect(BridgeDiscovery.parseAnnouncement(packet(
      '{"protocol":"lan-chat-bridge","type":"bridge","version":1,"port":65536}',
    )), isNull);
    expect(BridgeDiscovery.parseAnnouncement(packet('not json')), isNull);
  });

  test('receives a real UDP reply and releases its socket', () async {
    final found = Completer<BridgeAddress>();
    final errors = <Object>[];
    final discovery = BridgeDiscovery(
      listenPort: 0,
      queryPort: 1237,
      onBridge: (bridge) {
        if (!found.isCompleted) found.complete(bridge);
      },
      onError: errors.add,
    );
    await discovery.start();
    final port = discovery.localPort!;
    final sender = await RawDatagramSocket.bind(InternetAddress.loopbackIPv4, 0);
    try {
      sender.send(utf8.encode(
        '{"protocol":"lan-chat-bridge","type":"bridge","version":1,"port":8765}',
      ), InternetAddress.loopbackIPv4, port);
      expect((await found.future.timeout(const Duration(seconds: 3))).port, 8765);
      expect(errors, isEmpty);
    } finally {
      sender.close();
      await discovery.close();
    }
    final rebound = await RawDatagramSocket.bind(InternetAddress.anyIPv4, port);
    rebound.close();
  });

  test('rejects concurrent starts and can restart after closing', () async {
    final discovery = BridgeDiscovery(
      listenPort: 0, onBridge: (_) {}, onError: (error) => fail('$error'),
    );
    final first = discovery.start();
    await expectLater(discovery.start(), throwsStateError);
    await first;
    await discovery.close();
    await discovery.start();
    await discovery.close();
  });

  test('pauses broadcast queries while connected and resumes them later', () async {
    final receiver = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
    final packet = Completer<void>();
    var enabled = false;
    receiver.listen((event) {
      if (event == RawSocketEvent.read && receiver.receive() != null && !packet.isCompleted) {
        packet.complete();
      }
    });
    final discovery = BridgeDiscovery(
      listenPort: 0, queryPort: receiver.port, interval: const Duration(milliseconds: 100),
      shouldQuery: () => enabled, onBridge: (_) {}, onError: (error) => fail('$error'),
    );
    try {
      await discovery.start();
      await Future<void>.delayed(const Duration(milliseconds: 350));
      expect(packet.isCompleted, isFalse);
      enabled = true;
      await packet.future.timeout(const Duration(seconds: 3));
    } finally {
      await discovery.close();
      receiver.close();
    }
  });

  test('closing during startup cancels the pending listener', () async {
    final discovery = BridgeDiscovery(
      listenPort: 0, onBridge: (_) {}, onError: (error) => fail('$error'),
    );
    final starting = discovery.start();
    final failed = expectLater(starting, throwsStateError);
    await discovery.close();
    await failed;
    expect(discovery.localPort, isNull);
    await discovery.start();
    await discovery.close();
  });
}
