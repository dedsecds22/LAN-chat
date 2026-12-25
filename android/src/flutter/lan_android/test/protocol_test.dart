import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:lan_android/src/bridge_client.dart';
import 'package:lan_android/src/document_stream.dart';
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

class TestDocuments extends DocumentStreams {
  final List<int> written = [];
  final List<String> closed = [];
  bool failWrite = false;
  bool cancel = false;
  Completer<String?>? pendingDestination;
  DocumentSource? source;
  final List<int> sourceBytes = [];
  int offset = 0;
  @override
  Future<DocumentSource?> pickSource() async => source;
  @override
  Future<Uint8List> read(String id, int length) async {
    final end = (offset + length).clamp(0, sourceBytes.length);
    final bytes = Uint8List.fromList(sourceBytes.sublist(offset, end));
    offset = end;
    return bytes;
  }
  @override
  Future<void> closeSource(String id) async { closed.add(id); }
  @override
  Future<String?> pickDestination(String name) async {
    if (pendingDestination != null) return await pendingDestination!.future;
    return cancel ? null : 'destination';
  }
  @override
  Future<void> write(String id, List<int> bytes) async {
    if (failWrite) throw StateError('disk full');
    written.addAll(bytes);
  }
  @override
  Future<void> closeDestination(String id) async { closed.add(id); }
}

class RespondingPeer extends TestPeer {
  Future<void> Function(Map<String, dynamic>)? respond;
  @override
  Future<void> sendData(Map<String, dynamic> data) async {
    await super.sendData(data);
    await respond?.call(data);
  }
}

class CountingDocuments extends TestDocuments {
  int total = 0;
  int maxWrite = 0;
  @override
  Future<void> write(String id, List<int> bytes) async {
    total += bytes.length;
    if (bytes.length > maxWrite) maxWrite = bytes.length;
  }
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
    final documents = TestDocuments();
    final share = EasyShare(peer, (_) {}, documents: documents);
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
      expect(documents.written, [97]);
      await expectLater(share.handle({'type': 'easy_chunk', 'id': 'ok', 'index': 2, 'data': 'YQ=='}),
          throwsFormatException);
      await share.handle({'type': 'easy_end', 'id': 'ok', 'index': 1});
      expect(documents.closed, ['destination']);
      expect(peer.sent.last['type'], 'easy_complete');
    } finally {
      share.close();
      await peer.close();
    }
  });

  test('EasyShare accepts a 10 GiB offer without allocating the file', () async {
    final peer = TestPeer();
    final documents = TestDocuments();
    final share = EasyShare(peer, (_) {}, documents: documents);
    try {
      await share.handle({'type': 'easy_offer', 'id': 'large', 'name': 'large.bin',
        'size': 10 * 1024 * 1024 * 1024});
      expect(share.awaitingApproval, isTrue);
      await share.answer(true);
      expect(peer.sent.last['type'], 'easy_accept');
      expect(documents.written, isEmpty);
      await share.handle({'type': 'easy_error', 'id': 'large', 'error': 'cancelled'});
      expect(documents.closed, ['destination']);
    } finally {
      share.close();
      await peer.close();
    }
  });

  test('EasyShare streams more than the old 50 MiB limit in bounded chunks', () async {
    final peer = TestPeer();
    final documents = CountingDocuments();
    final share = EasyShare(peer, (_) {}, documents: documents);
    const size = 51 * 1024 * 1024;
    final encoded = base64Encode(Uint8List(EasyShare.chunkSize));
    var notifications = 0;
    share.addListener(() => notifications++);
    try {
      await share.handle({'type': 'easy_offer', 'id': 'large', 'name': 'large.bin', 'size': size});
      await share.answer(true);
      for (var index = 0; index < size ~/ EasyShare.chunkSize; index++) {
        await share.handle({'type': 'easy_chunk', 'id': 'large', 'index': index, 'data': encoded});
      }
      await share.handle({'type': 'easy_end', 'id': 'large', 'index': size ~/ EasyShare.chunkSize});
      expect(documents.total, size);
      expect(documents.maxWrite, EasyShare.chunkSize);
      expect(peer.sent.last['type'], 'easy_complete');
      expect(notifications, lessThan(10));
    } finally {
      share.close();
      await peer.close();
    }
  });

  test('EasyShare reports storage failures and cancelled destinations', () async {
    final peer = TestPeer();
    final documents = TestDocuments();
    final status = <String>[];
    final share = EasyShare(peer, status.add, documents: documents);
    try {
      documents.cancel = true;
      await share.handle({'type': 'easy_offer', 'id': 'a', 'name': 'x', 'size': 1});
      await share.answer(true);
      expect(peer.sent.last['type'], 'easy_reject');
      expect(share.busy, isFalse);
      documents.cancel = false;
      documents.failWrite = true;
      await share.handle({'type': 'easy_offer', 'id': 'b', 'name': 'x', 'size': 1});
      await share.answer(true);
      await share.handle({'type': 'easy_chunk', 'id': 'b', 'index': 0, 'data': 'YQ=='});
      expect(peer.sent.last['type'], 'easy_error');
      expect(documents.closed, ['destination']);
      expect(status.join(' '), contains('disk full'));
      expect(share.busy, isFalse);
    } finally {
      share.close();
      await peer.close();
    }
  });

  test('EasyShare streams a source and closes it after receiver confirmation', () async {
    final peer = RespondingPeer();
    final documents = TestDocuments()
      ..source = DocumentSource('source', 'file.bin', 3)
      ..sourceBytes.addAll([1, 2, 3]);
    final share = EasyShare(peer, (_) {}, documents: documents);
    peer.respond = (data) async {
      final type = data['type'];
      if (type == 'easy_offer') {
        await share.handle({'type': 'easy_accept', 'id': data['id']});
      } else if (type == 'easy_chunk') {
        await share.handle({'type': 'easy_ack', 'id': data['id'], 'index': 1});
      } else if (type == 'easy_end') {
        await share.handle({'type': 'easy_complete', 'id': data['id']});
      }
    };
    try {
      await share.chooseAndSend();
      expect(peer.sent.map((data) => data['type']),
          ['easy_offer', 'easy_chunk', 'easy_end']);
      expect(base64Decode(peer.sent[1]['data'] as String), [1, 2, 3]);
      expect(documents.closed, ['source']);
    } finally {
      share.close();
      await peer.close();
    }
  });

  test('destination opened after disconnect is closed without accepting', () async {
    final peer = TestPeer();
    final documents = TestDocuments()..pendingDestination = Completer<String?>();
    final share = EasyShare(peer, (_) {}, documents: documents);
    try {
      await share.handle({'type': 'easy_offer', 'id': 'a', 'name': 'x', 'size': 1});
      final selecting = share.answer(true);
      await share.handle({'type': 'easy_error', 'id': 'a', 'error': 'disconnected'});
      documents.pendingDestination!.complete('destination');
      await selecting;
      expect(documents.closed, ['destination']);
      expect(peer.sent.where((value) => value['type'] == 'easy_accept'), isEmpty);
      expect(share.busy, isFalse);
    } finally {
      share.close();
      await peer.close();
    }
  });
}
