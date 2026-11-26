import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:lan_android/src/bridge_client.dart';
import 'package:lan_android/src/easy_share.dart';
import 'package:lan_android/src/peer_session.dart';

class TestPeer extends PeerSession {
  final List<Map<String, dynamic>> sent = [];
  TestPeer() : super('peer', 'Partner', false, (_, __, ___) {}, (_) {}, (_) {});
  @override
  bool get open => true;
  @override
  Future<void> sendData(Map<String, dynamic> data) async { sent.add(data); }
}

void main() {
  test('verification matches the existing SHA-256 protocol', () {
    final a = 'a=fingerprint:sha-256 ${List.filled(32, 'AA').join(':')}\r\n';
    final b = 'a=fingerprint:sha-256 ${List.filled(32, 'bb').join(':')}\r\n';
    expect(verificationCode(a, b), '6173-CF9D-3267-E6B9');
    expect(verificationCode(b, a), verificationCode(a, b));
    expect(() => verificationCode(a, 'a=fingerprint:sha-256 12'), throwsFormatException);
    expect(() => verificationCode('$a$b', b), throwsFormatException);
  });

  test('bridge registers with matching origin and routes room messages', () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final registered = Completer<Map<String, dynamic>>();
    final room = Completer<Map<String, dynamic>>();
    final origin = Completer<String?>();
    server.listen((request) async {
      origin.complete(request.headers.value('origin'));
      final socket = await WebSocketTransformer.upgrade(request);
      socket.listen((event) {
        final value = jsonDecode(event as String) as Map<String, dynamic>;
        if (value['type'] == 'register') {
          registered.complete(value);
          socket.add(jsonEncode({'type': 'registered', 'id': 'me'}));
          socket.add(jsonEncode({'type': 'peers', 'peers': [
            {'id': 'me', 'name': 'Me'}, {'id': 'other', 'name': 'Other', 'platform': 'windows'}
          ]}));
          socket.add(jsonEncode({'type': 'room', 'name': 'Other', 'text': 'hello'}));
        } else {
          room.complete(value);
        }
      });
    });
    final received = Completer<Map<String, dynamic>>();
    final peersReady = Completer<void>();
    final client = BridgeClient('Me', (value) => received.complete(value), (_) {});
    client.addListener(() {
      if (client.peers.containsKey('other') && !peersReady.isCompleted) peersReady.complete();
    });
    try {
      await client.connect('127.0.0.1', server.port);
      expect(await origin.future, 'http://127.0.0.1:${server.port}');
      expect(await registered.future, {'type': 'register', 'name': 'Me'});
      await peersReady.future.timeout(const Duration(seconds: 5));
      expect(client.connected, isTrue);
      expect(client.peers, {'other': 'Other'});
      expect(client.platforms['other'], 'windows');
      expect((await received.future)['text'], 'hello');
      client.send({'type': 'room', 'text': 'reply'});
      expect(await room.future, {'type': 'room', 'text': 'reply'});
    } finally {
      await client.close();
      client.dispose();
      await server.close(force: true);
    }
  });

  test('EasyShare rejects oversized offers and requires approval before chunks', () async {
    final peer = TestPeer();
    final share = EasyShare(peer, (_) {});
    try {
      await share.handle({'type': 'easy_offer', 'id': 'large', 'name': 'x', 'size': EasyShare.receiveLimit + 1});
      expect(peer.sent.single['type'], 'easy_reject');
      await share.handle({'type': 'easy_offer', 'id': 'ok', 'name': 'x', 'size': 1});
      expect(share.awaitingApproval, isTrue);
      await expectLater(share.handle({'type': 'easy_chunk', 'id': 'ok', 'index': 0, 'data': 'YQ=='}),
          throwsFormatException);
      await share.answer(true);
      await share.handle({'type': 'easy_chunk', 'id': 'ok', 'index': 0, 'data': 'YQ=='});
      expect(peer.sent.last, {'type': 'easy_ack', 'id': 'ok', 'index': 1});
      await expectLater(share.handle({'type': 'easy_chunk', 'id': 'ok', 'index': 2, 'data': 'YQ=='}),
          throwsFormatException);
    } finally {
      share.close();
      await peer.close();
    }
  });
}
