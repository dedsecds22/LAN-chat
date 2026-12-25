import 'dart:async';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

import 'bridge_client.dart';
import 'easy_share.dart';
import 'peer_session.dart';
import 'screenshot_client.dart';

class LanAndroidControl extends StatefulWidget {
  final Control? parent;
  final Control control;
  const LanAndroidControl({super.key, required this.parent, required this.control});

  @override
  State<LanAndroidControl> createState() => _LanAndroidControlState();
}

class _Conversation {
  final PeerSession peer;
  late final EasyShare easy;
  late final ScreenshotClient screenshot;
  final List<String> history = [];
  _Conversation(this.peer, void Function(String) status) {
    easy = EasyShare(peer, status);
    screenshot = ScreenshotClient(peer, status);
    peer.onExtra = (data) => (data['type'] as String).startsWith('easy_')
        ? easy.handle(data) : screenshot.handle(data);
  }
  Future<void> close() async {
    easy.close();
    screenshot.close();
    await peer.close();
  }
}

class _LanAndroidControlState extends State<LanAndroidControl> {
  final name = TextEditingController();
  final host = TextEditingController();
  final port = TextEditingController(text: '8765');
  final message = TextEditingController();
  final keys = TextEditingController();
  final Map<String, _Conversation> conversations = {};
  final List<String> room = [];
  BridgeClient? bridge;
  String? selected;
  String status = 'Adj meg egy nevet és indítsd a keresést.';

  void update([String? value]) {
    if (!mounted) return;
    setState(() { if (value != null) status = value; });
  }

  void signal(String type, String destination, Map<String, dynamic> data) {
    final client = bridge;
    if (client == null) throw StateError('A híd nem érhető el.');
    client.send({'type': type, 'to': destination, 'data': data});
  }

  _Conversation conversation(String id) {
    return conversations.putIfAbsent(id, () {
      final client = bridge!;
      late _Conversation result;
      final peer = PeerSession(id, client.peers[id] ?? id, client.platforms[id] == 'windows',
          signal, update, (text) { result.history.add(text); update(); });
      result = _Conversation(peer, update);
      peer.addListener(update);
      result.easy.addListener(update);
      result.screenshot.addListener(update);
      return result;
    });
  }

  void route(Map<String, dynamic> value) {
    final type = value['type'];
    if (type == 'room' && value['name'] is String && value['text'] is String) {
      room.add('${value['from'] == bridge?.selfId ? 'Te' : value['name']}: ${value['text']}');
      update();
    } else if (type == 'room_error') {
      update('Közös üzenet küldése sikertelen: ${value['message']}');
    } else if (type == 'error') {
      final target = value['to'];
      final peer = target is String ? conversations[target]?.peer : null;
      if (peer != null && !peer.open) {
        unawaited(peer.reset('Jelzési hiba: ${value['message']}'));
      } else {
        update('Jelzési hiba: ${value['message']}');
      }
    } else if (const {'offer', 'answer', 'reject'}.contains(type) &&
        value['from'] is String && value['data'] is Map<String, dynamic>) {
      final id = value['from'] as String;
      if (type == 'offer' && !(bridge?.peers.containsKey(id) ?? false)) {
        try { signal('reject', id, {}); } catch (error) { update('Jelzési hiba: $error'); }
        return;
      }
      if (type != 'offer' && !conversations.containsKey(id)) return;
      final chat = conversation(id);
      if (type == 'offer') {
        selected ??= id;
        update('${chat.peer.name} kapcsolódni szeretne.');
      }
      unawaited(run(() => chat.peer.handleSignal(type as String, value['data'] as Map<String, dynamic>)));
    } else {
      update('Érvénytelen jelzés érkezett a hídtól.');
    }
  }

  Future<void> run(Future<void> Function() action) async {
    try { await action(); } catch (error) { update('Hiba: $error'); }
  }

  Future<void> start() async {
    final username = name.text.trim();
    if (username.isEmpty || username.length > 64) throw StateError('A név 1–64 karakter hosszú legyen.');
    if (bridge != null) return;
    final client = BridgeClient(username, route, update);
    bridge = client;
    client.addListener(update);
    update('Híd keresése a helyi hálózaton...');
    try {
      await client.start();
    } catch (error) {
      update('A hídkeresés nem indult: $error. Kézi kapcsolódás használható.');
    }
  }

  Future<void> manualConnect() async {
    final address = host.text.trim();
    final number = int.tryParse(port.text);
    if (address.isEmpty || number == null || number < 1 || number > 65535 ||
        address.contains(RegExp(r'[^a-zA-Z0-9.\-]'))) {
      throw StateError('Adj meg érvényes IPv4-címet vagy hosztnevet és portot.');
    }
    await start();
    await bridge!.connect(address, number);
  }

  Future<void> send() async {
    final text = message.text.trim();
    if (text.isEmpty || text.length > 4096) throw StateError('Az üzenet 1–4096 karakter hosszú legyen.');
    if (selected == null) {
      if (bridge == null) throw StateError('A híd nem érhető el.');
      bridge!.send({'type': 'room', 'text': text});
    } else {
      await conversation(selected!).peer.sendChat(text);
    }
    message.clear();
  }

  @override
  void dispose() {
    final client = bridge;
    client?.removeListener(update);
    if (client != null) unawaited(client.close().whenComplete(client.dispose));
    for (final chat in conversations.values) {
      chat.peer.removeListener(update);
      chat.easy.removeListener(update);
      chat.screenshot.removeListener(update);
      unawaited(chat.close());
    }
    name.dispose();
    host.dispose();
    port.dispose();
    message.dispose();
    keys.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final client = bridge;
    final ids = <String>{...?client?.peers.keys, ...conversations.keys};
    final chat = selected == null ? null : conversations[selected];
    final peer = chat?.peer;
    final history = chat?.history ?? room;
    final content = SafeArea(child: Column(children: [
      Padding(
        padding: const EdgeInsets.all(12),
        child: Row(children: [
          const Icon(Icons.chat_bubble, color: Color(0xff1a73e8)),
          const SizedBox(width: 8),
          const Expanded(child: Text('LAN Chat', style: TextStyle(fontSize: 22, fontWeight: FontWeight.w600))),
          Icon(client?.connected == true ? Icons.cloud_done : Icons.cloud_off,
              color: client?.connected == true ? Colors.green : Colors.grey),
        ]),
      ),
      if (client == null) Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12),
        child: Row(children: [
          Expanded(child: TextField(controller: name, maxLength: 64,
              decoration: const InputDecoration(labelText: 'Neved', counterText: ''))),
          const SizedBox(width: 8),
          FilledButton(onPressed: () => run(start), child: const Text('Keresés')),
        ]),
      ),
      if (client?.connected != true) Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        child: Row(children: [
          Expanded(child: TextField(controller: host, decoration: const InputDecoration(labelText: 'Híd címe'))),
          SizedBox(width: 70, child: TextField(controller: port, keyboardType: TextInputType.number,
              decoration: const InputDecoration(labelText: 'Port'))),
          IconButton(onPressed: () => run(manualConnect), icon: const Icon(Icons.login), tooltip: 'Kézi kapcsolódás'),
        ]),
      ),
      Padding(padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          child: Align(alignment: Alignment.centerLeft, child: Text(status, style: const TextStyle(fontSize: 13)))),
      SizedBox(height: 48, child: ListView(scrollDirection: Axis.horizontal, children: [
        Padding(padding: const EdgeInsets.symmetric(horizontal: 4),
          child: ChoiceChip(label: const Text('Közös szoba'), selected: selected == null,
              onSelected: (_) => setState(() => selected = null))),
        for (final id in ids) Padding(padding: const EdgeInsets.symmetric(horizontal: 4),
          child: ChoiceChip(label: Text(client?.peers[id] ?? conversations[id]?.peer.name ?? id),
              selected: selected == id, onSelected: (_) => setState(() { selected = id; conversation(id); }))),
      ])),
      if (peer != null) SingleChildScrollView(scrollDirection: Axis.horizontal, child: Row(children: [
        if (!peer.connecting)
          TextButton(onPressed: client?.connected == true ? () => run(peer.connect) : null, child: const Text('Kapcsolódás')),
        if (peer.connecting)
          TextButton(onPressed: () => run(() async {
            if (client?.connected == true) {
              await peer.reject();
            } else {
              await peer.reset('Kapcsolat lezárva.');
            }
          }), child: const Text('Bontás')),
        if (peer.code != null) Text('Kód: ${peer.code}', style: const TextStyle(fontWeight: FontWeight.bold)),
        if (peer.code != null && !peer.localApproved)
          TextButton(onPressed: peer.open ? () => run(peer.approve) : null, child: const Text('A kód egyezik')),
        if (peer.open)
          TextButton(onPressed: chat!.easy.busy ? null : () => run(chat.easy.chooseAndSend), child: const Text('Fájl küldése')),
        if (peer.ready && peer.remoteWindows && !peer.controlGranted)
          TextButton(onPressed: peer.controlRequested ? null : () => run(peer.requestControl), child: const Text('Vezérlés kérése')),
        if (peer.ready && peer.remoteWindows && !peer.screenGranted)
          TextButton(onPressed: peer.screenRequested ? null : () => run(chat!.screenshot.requestPermission), child: const Text('Képernyőkép engedély')),
        if (peer.ready && peer.screenGranted)
          TextButton(onPressed: () => run(chat!.screenshot.capture), child: const Text('Képernyőkép')),
      ])),
      if (chat?.easy.awaitingApproval == true)
        Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
          Text('Fájl: ${chat!.easy.incoming!['name']} (${chat.easy.incoming!['size']} bájt). '
              'A partner nincs hitelesítve. Válassz mentési helyet.'),
          TextButton(onPressed: () => run(() => chat.easy.answer(true)), child: const Text('Elfogadás')),
          TextButton(onPressed: () => run(() => chat.easy.answer(false)), child: const Text('Elutasítás')),
        ]),
      if (peer?.controlGranted == true) Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12),
        child: Row(children: [
          Expanded(child: TextField(controller: keys, decoration: const InputDecoration(labelText: 'Billentyűk (pl. ctrl+c)'))),
          IconButton(onPressed: () => run(() => peer!.sendKeys(keys.text)), icon: const Icon(Icons.keyboard)),
        ]),
      ),
      if (chat?.screenshot.image != null)
        SizedBox(height: 120, child: Image.memory(chat!.screenshot.image!, fit: BoxFit.contain,
            errorBuilder: (_, __, ___) => const Text('A kép nem jeleníthető meg.'))),
      const Divider(),
      Expanded(child: history.isEmpty
          ? const Center(child: Text('Még nincs üzenet.'))
          : ListView.builder(itemCount: history.length, itemBuilder: (_, index) =>
              Padding(padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4), child: SelectableText(history[index])))),
      Padding(padding: const EdgeInsets.all(12), child: Row(children: [
        Expanded(child: TextField(controller: message, maxLength: 4096, minLines: 1, maxLines: 3,
            decoration: InputDecoration(labelText: selected == null ? 'Közös üzenet' : 'Privát üzenet', counterText: ''))),
        IconButton(onPressed: (selected == null ? client?.connected == true : peer?.ready == true) ? () => run(send) : null,
            icon: const Icon(Icons.send), tooltip: 'Küldés'),
      ])),
    ]));
    return constrainedControl(context, content, widget.parent, widget.control);
  }
}
