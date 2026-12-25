import 'package:flutter/services.dart';

class DocumentSource {
  final String id;
  final String name;
  final int size;
  DocumentSource(this.id, this.name, this.size);
}

class DocumentStreams {
  static const _channel = MethodChannel('hu.lanchat.lan_android/files');

  Future<DocumentSource?> pickSource() async {
    final value = await _channel.invokeMapMethod<String, dynamic>('pickSource');
    if (value == null) return null;
    final id = value['id'];
    final name = value['name'];
    final size = value['size'];
    if (id is! String || name is! String || size is! int) {
      if (id is String) await closeSource(id);
      throw const FormatException('Érvénytelen fájladatok');
    }
    return DocumentSource(id, name, size);
  }

  Future<String?> pickDestination(String name) async {
    final value = await _channel.invokeMapMethod<String, dynamic>(
        'pickDestination', {'name': name});
    if (value == null) return null;
    final id = value['id'];
    if (id is! String) throw const FormatException('Érvénytelen célfájl');
    return id;
  }

  Future<Uint8List> read(String id, int length) async {
    final value = await _channel.invokeMethod<Uint8List>('read', {'id': id, 'length': length});
    if (value == null) throw StateError('A fájl nem olvasható.');
    return value;
  }

  Future<void> write(String id, Uint8List bytes) =>
      _channel.invokeMethod<void>('write', {'id': id, 'data': bytes});

  Future<void> closeSource(String id) =>
      _channel.invokeMethod<void>('closeSource', {'id': id});

  Future<void> closeDestination(String id) =>
      _channel.invokeMethod<void>('closeDestination', {'id': id});
}
