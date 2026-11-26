import 'dart:async';
import 'dart:convert';
import 'dart:html' as html;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';

const roomKey = '__lan_room__';

class LanWebrtcControl extends StatefulWidget {
  final Control? parent;
  final Control control;

  const LanWebrtcControl({super.key, required this.parent, required this.control});

  @override
  State<LanWebrtcControl> createState() => _LanWebrtcControlState();
}

class _LanWebrtcControlState extends State<LanWebrtcControl> {
  final name = TextEditingController();
  final Map<String, String> peers = {};
  final Map<String, String> knownNames = {};
  final Map<String, String> platforms = {};
  final Map<String, String> notices = {};
  final Map<String, GlobalKey<_SessionViewState>> sessions = {
    '': GlobalKey<_SessionViewState>(),
    roomKey: GlobalKey<_SessionViewState>(),
  };
  html.WebSocket? socket;
  String? selfId;
  String? selected;
  String status = 'Adj meg egy felhasználónevet.';

  void select(String? peer) {
    if (peer != null) sessions.putIfAbsent(peer, () => GlobalKey<_SessionViewState>());
    setState(() {
      selected = peer;
      notices.remove(peer);
    });
  }

  void notifyOther(String peer, String? text) {
    if (peer.isEmpty || peer == selected || !mounted) return;
    setState(() => notices[peer] = '${peers[peer] ?? peer}: ${text ?? 'új üzenet érkezett.'}');
  }

  void connectServer() {
    final username = name.text.trim();
    if (username.isEmpty || username.length > 64) {
      setState(() => status = 'A név 1–64 karakter hosszú legyen.');
      return;
    }
    if (socket != null) return;
    final scheme = html.window.location.protocol == 'https:' ? 'wss' : 'ws';
    final ws = html.WebSocket('$scheme://${html.window.location.host}/signal');
    socket = ws;
    ws.onOpen.listen((_) {
      if (!mounted) return;
      ws.sendString(jsonEncode({'type': 'register', 'name': username}));
      setState(() => status = 'Kapcsolódás...');
    });
    ws.onMessage.listen((event) {
      if (!mounted) return;
      try {
        final value = jsonDecode(event.data as String);
        if (value is! Map<String, dynamic>) throw const FormatException('Érvénytelen jelzés');
        routeSignal(value);
      } on FormatException catch (error) {
        setState(() => status = 'Jelzési hiba: $error');
      }
    });
    ws.onError.listen((_) {
      if (mounted) setState(() => status = 'Nem sikerült kapcsolódni a jelzésközvetítőhöz.');
    });
    ws.onClose.listen((_) {
      if (!mounted) return;
      socket = null;
      selfId = null;
      setState(() => status = 'A jelzésközvetítő kapcsolata megszakadt.');
      for (final key in sessions.values) {
        key.currentState?.refresh(status, false);
      }
    });
    setState(() => status = 'Kapcsolódás...');
  }

  void signal(String type, String destination, Map<String, dynamic> data) {
    if (socket?.readyState != html.WebSocket.OPEN) {
      throw StateError('A jelzésközvetítő nem érhető el.');
    }
    socket!.sendString(jsonEncode({'type': type, 'to': destination, 'data': data}));
  }

  void routeSignal(Map<String, dynamic> value) {
    final type = value['type'];
    if (type == 'registered' && value['id'] is String) {
      selfId = value['id'] as String;
      setState(() => status = 'Csatlakozva a jelzésközvetítőhöz.');
      sessions[selected ?? '']?.currentState?.refresh(status);
      return;
    }
    if (type == 'room' && value['name'] is String && value['text'] is String) {
      final room = sessions[roomKey]?.currentState;
      if (room != null) {
        final sender = value['from'] == selfId ? 'Te' : value['name'] as String;
        room.history.add('${room.timestamp()} $sender: ${value['text']}');
        room.refresh();
        if (selected != roomKey) {
          setState(() => notices[roomKey] = 'Új üzenet a közös szobában.');
        }
      }
      return;
    }
    if (type == 'room_error') {
      sessions[roomKey]?.currentState?.refresh('Közös üzenet küldése sikertelen: ${value['message']}');
      return;
    }
    if (type == 'peers' && value['peers'] is List) {
      peers.clear();
      platforms.clear();
      for (final item in value['peers'] as List) {
        if (item is Map && item['id'] is String && item['name'] is String &&
            item['id'] != selfId) {
          peers[item['id'] as String] = item['name'] as String;
          knownNames[item['id'] as String] = item['name'] as String;
          if (item['platform'] is String) platforms[item['id'] as String] = item['platform'] as String;
        }
      }
      for (final entry in sessions.entries) {
        final state = entry.value.currentState;
        if (state != null && (state.remoteId != null || state.history.isNotEmpty || state.easyDownload != null)) {
          peers.putIfAbsent(entry.key, () => state.remoteName ?? knownNames[entry.key] ?? entry.key);
          if (state!.remoteWindows) platforms[entry.key] = 'windows';
        }
      }
      if (selected != roomKey && !peers.containsKey(selected)) selected = null;
      setState(() {});
      return;
    }
    if (type == 'error') {
      final target = value['to'];
      final state = target is String ? sessions[target]?.currentState : null;
      if (state != null) {
        state.resetPeer('Jelzési hiba: ${value['message']}');
      } else {
        setState(() => status = 'Jelzési hiba: ${value['message']}');
        sessions[selected ?? '']?.currentState?.refresh(status);
      }
      return;
    }
    final peer = value['from'];
    if (peer is! String || value['data'] is! Map<String, dynamic>) {
      setState(() => status = 'Érvénytelen jelzés érkezett a közvetítőtől.');
      return;
    }
    if (type == 'offer' && !peers.containsKey(peer)) {
      try {
        signal('reject', peer, {});
      } catch (error) {
        setState(() => status = 'Nem sikerült visszautasítani a kapcsolatot: $error');
      }
      return;
    }
    var key = sessions[peer];
    if (type == 'offer' && key == null) {
      key = GlobalKey<_SessionViewState>();
      sessions[peer] = key;
      if (selected == null) selected = peer;
      setState(() {});
    }
    if (type == 'offer') notifyOther(peer, 'kapcsolódni szeretne.');
    if (key == null) return;
    final target = key;
    if (target.currentState != null) {
      unawaited(target.currentState!.handleSignal(value));
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && target.currentState != null) {
          unawaited(target.currentState!.handleSignal(value));
        }
      });
    }
  }

  @override
  void dispose() {
    socket?.close();
    name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ids = sessions.keys.toList();
    return constrainedControl(context, IndexedStack(
      index: ids.indexOf(selected ?? ''),
      children: ids.map((id) => _SessionView(key: sessions[id], owner: this, peer: id)).toList(),
    ), widget.parent, widget.control);
  }
}

class _SessionView extends StatefulWidget {
  final _LanWebrtcControlState owner;
  final String peer;

  const _SessionView({super.key, required this.owner, required this.peer});

  @override
  State<_SessionView> createState() => _SessionViewState();
}

class _SessionViewState extends State<_SessionView> {
  TextEditingController get name => widget.owner.name;
  Map<String, String> get peers => widget.owner.peers;
  Map<String, String> get platforms => widget.owner.platforms;
  html.WebSocket? get socket => widget.owner.socket;
  String? get selfId => widget.owner.selfId;
  String? get selected => widget.owner.selected;
  set selected(String? value) => widget.owner.select(value);

  final message = TextEditingController();
  final keys = TextEditingController();
  final mobileScroll = ScrollController();
  final List<String> history = [];
  final Map<String, int> pending = {};
  final Map<String, Timer> pendingTimers = {};
  html.RtcPeerConnection? pc;
  html.RtcDataChannel? channel;
  String? remoteId;
  String? remoteName;
  String? verification;
  String status = 'Adj meg egy felhasználónevet.';
  bool localApproved = false;
  bool remoteApproved = false;
  bool remoteWindows = false;
  bool controlRequested = false;
  bool controlGranted = false;
  bool screenRequested = false;
  bool screenGranted = false;
  String? screenId;
  int? screenSize;
  int screenIndex = 0;
  int screenReceived = 0;
  BytesBuilder screenBuffer = BytesBuilder(copy: false);
  Uint8List? screenImage;
  Timer? screenTimer;
  String? shortcut;
  final Set<String> pendingControl = {};
  int sequence = 0;
  int generation = 0;
  Timer? connectionTimer;
  late final SemanticsHandle semantics;
  static const int easyLimit = 100 * 1024 * 1024;
  static const int easySendLimit = 10 * 1024 * 1024 * 1024;
  static const int easyChunk = 8192;
  static const int easyWindow = 32;
  Map<String, dynamic>? easyIncoming;
  String? easyOutgoing;
  Completer<Map<String, dynamic>>? easyResponse;
  String? easyRemoteError;
  BytesBuilder? easyBuffer;
  int easyBytes = 0;
  int easyIndex = 0;
  Uint8List? easyDownload;
  String? easyDownloadName;
  Timer? easyTimer;

  @override
  void initState() {
    super.initState();
    status = widget.owner.status;
    semantics = WidgetsBinding.instance.ensureSemantics();
  }

  void refresh([String? text, bool notify = true]) {
    if (!mounted) return;
    setState(() {
      if (text != null) status = text;
    });
    if (notify && text != null) widget.owner.notifyOther(widget.peer, text);
  }

  void scrollMobileChat({bool force = false}) {
    if (!mobileScroll.hasClients ||
        (!force && mobileScroll.position.extentAfter > 100)) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && mobileScroll.hasClients) {
        mobileScroll.jumpTo(mobileScroll.position.maxScrollExtent);
      }
    });
  }

  void connectServer() => widget.owner.connectServer();

  void signal(String type, String destination, Map<String, dynamic> data) =>
      widget.owner.signal(type, destination, data);

  Future<String> makeLocalDescription(html.RtcPeerConnection connection, String type) async {
    final complete = Completer<void>();
    final sub = connection.onIceCandidate.listen((event) {
      if (event.candidate == null && !complete.isCompleted) complete.complete();
    });
    try {
      final desc = type == 'offer' ? await connection.createOffer() : await connection.createAnswer();
      await connection.setLocalDescription({'type': type, 'sdp': desc.sdp});
      if (connection.iceGatheringState != 'complete') {
        await complete.future.timeout(const Duration(seconds: 15));
      }
      final sdp = connection.localDescription?.sdp;
      if (sdp == null) throw StateError('Hiányzik a helyi kapcsolatleírás.');
      return sdp;
    } finally {
      await sub.cancel();
    }
  }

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

  void updateVerification(html.RtcPeerConnection connection) {
    final local = connection.localDescription?.sdp;
    final remote = connection.remoteDescription?.sdp;
    if (local == null || remote == null) throw StateError('Hiányzó kapcsolatleírás.');
    final fingerprints = [fingerprint(local), fingerprint(remote)]..sort();
    final digest = sha256.convert(utf8.encode(fingerprints.join(':'))).toString().substring(0, 16);
    verification = '${digest.substring(0, 4)}-${digest.substring(4, 8)}-'
        '${digest.substring(8, 12)}-${digest.substring(12, 16)}'.toUpperCase();
    refresh('Hasonlítsátok össze az ellenőrzőkódot másik csatornán.');
  }

  html.RtcPeerConnection newConnection(String peer) {
    final connection = html.RtcPeerConnection({'iceServers': []});
    pc = connection;
    remoteId = peer;
    remoteName = peers[peer] ?? peer;
    remoteWindows = platforms[peer] == 'windows';
    connectionTimer = Timer(const Duration(seconds: 30), () {
      if (pc == connection) resetPeer('A kapcsolatépítés időtúllépés miatt sikertelen.');
    });
    connection.onDataChannel.listen((event) {
      if (pc != connection || channel != null || event.channel == null) {
        event.channel?.close();
        return;
      }
      attachChannel(event.channel!);
    });
    connection.onConnectionStateChange.listen((_) {
      if (pc == connection && (connection.connectionState == 'failed' ||
          connection.connectionState == 'closed')) {
        resetPeer('A közvetlen kapcsolat megszakadt.');
      }
    });
    return connection;
  }

  Future<void> startPeer() async {
    final peer = selected;
    if (peer == null || pc != null) return;
    final current = ++generation;
    try {
      final connection = newConnection(peer);
      attachChannel(connection.createDataChannel('chat'));
      refresh('Kapcsolat építése...');
      final sdp = await makeLocalDescription(connection, 'offer');
      if (current != generation) return;
      signal('offer', peer, {'sdp': sdp});
    } catch (error) {
      if (current == generation) resetPeer('Kapcsolódási hiba: $error');
    }
  }

  Future<void> handleSignal(Map<String, dynamic> value) async {
    final type = value['type'];
    final from = value['from'];
    final data = value['data'];
    if (from is! String || data is! Map<String, dynamic>) {
      refresh('Érvénytelen jelzés érkezett a közvetítőtől.');
      return;
    }
    if (type == 'reject' && from == remoteId) {
      resetPeer('A partner elutasította a kapcsolatot.');
      return;
    }
    if (type == 'offer') {
      if (pc != null || !peers.containsKey(from)) {
        try {
          signal('reject', from, {});
        } catch (error) {
          refresh('Nem sikerült visszautasítani a kapcsolatot: $error');
        }
        return;
      }
      final current = ++generation;
      try {
        if (data['sdp'] is! String) throw const FormatException('Hiányzó ajánlat');
        final connection = newConnection(from);
        refresh('${peers[from]} kapcsolódni szeretne...');
        await connection.setRemoteDescription({'type': 'offer', 'sdp': data['sdp']});
        final sdp = await makeLocalDescription(connection, 'answer');
        if (current != generation) return;
        updateVerification(connection);
        signal('answer', from, {'sdp': sdp});
      } catch (error) {
        if (current == generation) resetPeer('Kapcsolódási hiba: $error');
      }
      return;
    }
    if (type == 'answer' && from == remoteId && pc != null) {
      final current = generation;
      try {
        if (data['sdp'] is! String) throw const FormatException('Hiányzó válasz');
        final connection = pc!;
        await connection.setRemoteDescription({'type': 'answer', 'sdp': data['sdp']});
        if (current == generation) updateVerification(connection);
      } catch (error) {
        if (current == generation) resetPeer('Kapcsolódási hiba: $error');
      }
    }
  }

  void attachChannel(html.RtcDataChannel dataChannel) {
    channel = dataChannel;
    void opened() {
      if (channel != dataChannel) return;
      connectionTimer?.cancel();
      connectionTimer = null;
      refresh();
    }
    dataChannel.onOpen.listen((_) => opened());
    dataChannel.onClose.listen((_) {
      if (channel == dataChannel) resetPeer('A közvetlen kapcsolat lezárult.');
    });
    dataChannel.onError.listen((_) {
      if (channel == dataChannel) resetPeer('WebRTC-adatcsatorna hiba.');
    });
    dataChannel.onMessage.listen((event) {
      if (channel != dataChannel) return;
      try {
        if (event.data is! String || (event.data as String).length > 16000) {
          throw const FormatException('Érvénytelen adat');
        }
        final data = jsonDecode(event.data as String);
        if (data is! Map<String, dynamic>) throw const FormatException('Érvénytelen üzenet');
        if (data['type'] == 'approved') {
          remoteApproved = true;
          refresh(localApproved ? 'Mindkét fél jóváhagyta a kapcsolatot.' : 'A partner jóváhagyta.');
        } else if (data['type'] == 'chat' && localApproved && remoteApproved &&
            data['text'] is String && data['id'] is String &&
            (data['text'] as String).length <= 4096) {
          scrollMobileChat();
          history.add('${timestamp()} ${remoteName ?? 'Partner'}: ${data['text']}');
          widget.owner.notifyOther(widget.peer, 'új üzenet érkezett.');
          dataChannel.sendString(jsonEncode({'type': 'ack', 'id': data['id']}));
          refresh();
        } else if (data['type'] == 'ack' && localApproved && remoteApproved &&
            data['id'] is String && pending.containsKey(data['id'])) {
          final index = pending.remove(data['id'])!;
          pendingTimers.remove(data['id'])?.cancel();
          history[index] = history[index].replaceFirst('[küldés...]', '[kézbesítve]');
          refresh();
        } else if (data['type'] == 'control_request' && localApproved && remoteApproved) {
          dataChannel.sendString(jsonEncode({'type': 'control_denied'}));
        } else if (data['type'] == 'control_granted' && controlRequested && localApproved && remoteApproved) {
          controlRequested = false;
          controlGranted = true;
          refresh('A Windows-partner engedélyezte a billentyűvezérlést.');
        } else if (data['type'] == 'control_denied' && controlRequested && localApproved && remoteApproved) {
          controlRequested = false;
          refresh('A partner elutasította a billentyűvezérlést.');
        } else if (data['type'] == 'control_revoked' && controlGranted && localApproved && remoteApproved) {
          controlGranted = false;
          refresh('A partner visszavonta a billentyűvezérlést.');
        } else if (data['type'] == 'control_result' && localApproved && remoteApproved &&
            data['id'] is String && data['ok'] is bool) {
          if (pendingControl.remove(data['id'])) {
            refresh(data['ok'] == true ? 'A partner végrehajtotta a billentyűkombinációt.' :
                'Billentyűküldési hiba: ${data['error'] ?? 'ismeretlen hiba'}');
          } else {
            refresh('Későn érkezett billentyű-visszaigazolás.');
          }
        } else if (data['type'] is String && (data['type'] as String).startsWith('easy_')) {
          handleEasy(data);
        } else if (data['type'] is String && (data['type'] as String).startsWith('screenshot_')
            && localApproved && remoteApproved) {
          handleScreenshot(data, dataChannel);
        } else {
          throw const FormatException('Nem engedélyezett üzenet');
        }
      } on FormatException catch (error) {
        resetPeer('Hibás üzenet: $error');
      }
    });
    if (dataChannel.readyState == 'open') opened();
  }

  void approve() {
    if (verification == null || channel?.readyState != 'open') return;
    localApproved = true;
    channel!.sendString(jsonEncode({'type': 'approved'}));
    refresh(remoteApproved ? 'Mindkét fél jóváhagyta a kapcsolatot.' : 'Várakozás a partnerre...');
  }

  void send() {
    final text = message.text.trim();
    if (widget.peer == roomKey) {
      if (socket?.readyState != html.WebSocket.OPEN || selfId == null || text.isEmpty) return;
      if (text.length > 4096) {
        refresh('Az üzenet legfeljebb 4096 karakter lehet.');
        return;
      }
      try {
        socket!.sendString(jsonEncode({'type': 'room', 'text': text}));
        message.clear();
        refresh();
      } catch (error) {
        refresh('A közös üzenet küldése sikertelen: $error');
      }
      return;
    }
    if (!localApproved || !remoteApproved || channel?.readyState != 'open' || text.isEmpty) return;
    if (text.length > 4096) {
      refresh('Az üzenet legfeljebb 4096 karakter lehet.');
      return;
    }
    final id = '${++sequence}';
    try {
      channel!.sendString(jsonEncode({'type': 'chat', 'id': id, 'text': text}));
      pending[id] = history.length;
      scrollMobileChat(force: true);
      history.add('${timestamp()} Te: $text [küldés...]');
      pendingTimers[id] = Timer(const Duration(seconds: 15), () {
        final index = pending.remove(id);
        pendingTimers.remove(id);
        if (index != null) {
          history[index] = history[index].replaceFirst('[küldés...]', '[nincs visszaigazolás]');
          refresh();
        }
      });
      message.clear();
      refresh();
    } catch (error) {
      refresh('Az üzenet küldése sikertelen: $error');
    }
  }

  void sendEasy(Map<String, dynamic> value) {
    if (channel?.readyState != 'open') throw StateError('Az EasyShare-kapcsolat megszakadt');
    channel!.sendString(jsonEncode(value));
  }

  Future<Map<String, dynamic>> waitEasy() async {
    final response = Completer<Map<String, dynamic>>();
    easyResponse = response;
    try {
      return await response.future.timeout(const Duration(seconds: 120));
    } finally {
      if (easyResponse == response) easyResponse = null;
    }
  }

  void chooseEasyFile() {
    if (channel?.readyState != 'open' || easyIncoming != null || easyOutgoing != null) return;
    final input = html.FileUploadInputElement();
    input.onChange.first.then((_) {
      final files = input.files;
      if (files == null || files.isEmpty) return;
      unawaited(offerEasy(files.first));
    });
    input.click();
  }

  Future<void> offerEasy(html.File file) async {
    if (file.size > easySendLimit) {
      refresh('EasyShare: a fájl legfeljebb 10 GiB lehet.');
      return;
    }
    if (easyIncoming != null || easyOutgoing != null || channel?.readyState != 'open') return;
    final id = 'easy-${++sequence}';
    final oldChannel = channel;
    easyOutgoing = id;
    easyRemoteError = null;
    try {
      final response = waitEasy();
      sendEasy({'type': 'easy_offer', 'id': id, 'name': file.name, 'size': file.size});
      refresh('EasyShare: várakozás a fogadásra: ${file.name}');
      final first = await response;
      if (first['type'] == 'easy_reject' || first['type'] == 'easy_error') {
        refresh('EasyShare: ${first['error'] ?? 'a partner elutasította vagy megszakította a fájlt.'}');
        return;
      }
      if (first['type'] != 'easy_accept') throw StateError('A partner elutasította a fájlt');
      var offset = 0;
      var index = 0;
      while (offset < file.size) {
        for (var i = 0; i < easyWindow && offset < file.size; i++) {
          final end = (offset + easyChunk).clamp(0, file.size);
          final reader = html.FileReader();
          reader.readAsDataUrl(file.slice(offset, end));
          await reader.onLoadEnd.first;
          if (easyRemoteError != null) {
            refresh('EasyShare-hiba: $easyRemoteError');
            return;
          }
          if (reader.error != null || reader.result is! String) {
            throw StateError('A fájl nem olvasható');
          }
          if (easyOutgoing != id || channel != oldChannel) throw StateError('A kapcsolat megszakadt');
          final result = reader.result as String;
          final separator = result.indexOf(',');
          if (separator < 0) throw const FormatException('Érvénytelen fájlrészlet');
          sendEasy({'type': 'easy_chunk', 'id': id, 'index': index++,
              'data': result.substring(separator + 1)});
          offset = end;
        }
        final ack = await waitEasy();
        if (ack['type'] == 'easy_error') {
          refresh('EasyShare-hiba: ${ack['error']}');
          return;
        }
        if (ack['type'] != 'easy_ack' || ack['index'] != index) {
          throw const FormatException('Hibás fájlátviteli visszaigazolás');
        }
        refresh('EasyShare küldés: $offset/${file.size} bájt');
      }
      final completion = waitEasy();
      sendEasy({'type': 'easy_end', 'id': id, 'index': index});
      final result = await completion;
      if (result['type'] == 'easy_error') {
        refresh('EasyShare-hiba: ${result['error']}');
        return;
      }
      if (result['type'] != 'easy_complete') throw StateError('A fájl fogadása sikertelen');
      refresh('EasyShare: a fájl megérkezett a partnerhez.');
    } catch (error) {
      if (channel == oldChannel && channel?.readyState == 'open') {
        sendEasy({'type': 'easy_error', 'id': id, 'error': '$error'});
      }
      refresh('EasyShare-hiba: $error');
    } finally {
      if (easyOutgoing == id) easyOutgoing = null;
      refresh();
    }
  }

  void handleEasy(Map<String, dynamic> data) {
    final type = data['type'];
    final id = data['id'];
    if (id is! String || id.isEmpty || id.length > 64) {
      throw const FormatException('Érvénytelen fájlazonosító');
    }
    if (type == 'easy_offer') {
      final filename = data['name'];
      final size = data['size'];
      if (filename is! String || filename.isEmpty || filename.length > 255 ||
          filename.contains(RegExp(r'[/\\\x00-\x1f]')) ||
          size is! int || size < 0 || size > easySendLimit) {
        throw const FormatException('Érvénytelen fájlajánlat');
      }
      if (size > easyLimit || easyIncoming != null || easyOutgoing != null || easyDownload != null) {
        sendEasy({'type': 'easy_reject', 'id': id,
            'error': size > easyLimit ? 'A böngészős korlát 100 MiB.' : 'A fogadó foglalt.'});
        refresh(size > easyLimit ? 'EasyShare: a böngésző legfeljebb 100 MiB-ot fogad.' :
            'EasyShare: előbb fejezd be a másik fájlt.');
      } else {
        easyIncoming = data;
        armEasyTimer();
        refresh('EasyShare: $remoteName fájlt küldene: $filename ($size bájt)');
      }
    } else if (easyOutgoing == id && const {
      'easy_accept', 'easy_reject', 'easy_ack', 'easy_complete', 'easy_error'
    }.contains(type)) {
      if (type == 'easy_error' && (easyResponse == null || easyResponse!.isCompleted)) {
        easyRemoteError = '${data['error'] ?? 'A fogadás megszakadt'}';
      } else if (easyResponse == null || easyResponse!.isCompleted) {
        throw const FormatException('Váratlan fájlátviteli válasz');
      } else {
        easyResponse!.complete(data);
      }
    } else if (easyIncoming?['id'] == id && type == 'easy_error') {
      easyIncoming = null;
      easyBuffer = null;
      easyTimer?.cancel();
      refresh('EasyShare-hiba: ${data['error']}');
    } else if (easyIncoming?['id'] == id && easyBuffer != null && type == 'easy_chunk') {
      final raw = data['data'];
      if (data['index'] is! int || data['index'] != easyIndex || raw is! String || raw.length > 10924) {
        throw const FormatException('Érvénytelen fájlrészlet');
      }
      final chunk = base64Decode(raw);
      if (chunk.isEmpty || chunk.length > easyChunk ||
          easyBytes + chunk.length > (easyIncoming!['size'] as int)) {
        throw const FormatException('Érvénytelen fájlrészlet');
      }
      easyBuffer!.add(chunk);
      armEasyTimer();
      easyBytes += chunk.length;
      easyIndex++;
      if (easyIndex % easyWindow == 0 || easyBytes == easyIncoming!['size']) {
        sendEasy({'type': 'easy_ack', 'id': id, 'index': easyIndex});
      }
    } else if (easyIncoming?['id'] == id && easyBuffer != null && type == 'easy_end') {
      if (data['index'] != easyIndex || easyBytes != easyIncoming!['size']) {
        throw const FormatException('Hiányos fájl');
      }
      easyDownload = easyBuffer!.takeBytes();
      easyDownloadName = easyIncoming!['name'] as String;
      easyIncoming = null;
      easyBuffer = null;
      easyTimer?.cancel();
      sendEasy({'type': 'easy_complete', 'id': id});
      refresh('EasyShare: fájl fogadva. A mentéshez válaszd a letöltést.');
    } else if (type == 'easy_error') {
      refresh('EasyShare-hiba: ${data['error']}');
    } else {
      throw const FormatException('Váratlan fájlátviteli üzenet');
    }
  }

  void answerEasy(bool accept) {
    final offer = easyIncoming;
    if (offer == null || easyBuffer != null) return;
    if (accept) {
      easyBuffer = BytesBuilder(copy: false);
      easyBytes = easyIndex = 0;
    } else {
      easyIncoming = null;
      easyTimer?.cancel();
    }
    sendEasy({'type': accept ? 'easy_accept' : 'easy_reject', 'id': offer['id']});
    refresh(accept ? 'EasyShare: fájl fogadása...' : 'EasyShare: fájl elutasítva.');
  }

  void armEasyTimer() {
    easyTimer?.cancel();
    easyTimer = Timer(const Duration(seconds: 120), () {
      final id = easyIncoming?['id'];
      easyIncoming = null;
      easyBuffer = null;
      if (id is String && channel?.readyState == 'open') {
        sendEasy({'type': 'easy_error', 'id': id, 'error': 'Időtúllépés'});
      }
      refresh('EasyShare: a fogadás időtúllépés miatt megszakadt.');
    });
  }

  void downloadEasy() {
    if (easyDownload == null || easyDownloadName == null) return;
    try {
      final url = html.Url.createObjectUrlFromBlob(html.Blob([easyDownload!]));
      final anchor = html.AnchorElement(href: url)..download = easyDownloadName!;
      anchor.click();
      Future.delayed(const Duration(seconds: 30), () => html.Url.revokeObjectUrl(url));
      easyDownload = null;
      easyDownloadName = null;
      refresh('EasyShare: a letöltés elindult.');
    } catch (error) {
      refresh('EasyShare: nem sikerült elindítani a letöltést: $error');
    }
  }

  void requestControl() {
    if (!localApproved || !remoteApproved || channel?.readyState != 'open' ||
        !remoteWindows || controlRequested || controlGranted) return;
    try {
      channel!.sendString(jsonEncode({'type': 'control_request'}));
      controlRequested = true;
      refresh('Várakozás a Windows-partner vezérlési engedélyére.');
    } catch (error) {
      refresh('A vezérlési kérés sikertelen: $error');
    }
  }

  void sendKeys() {
    if (!localApproved || !remoteApproved || channel?.readyState != 'open' || !controlGranted) return;
    final value = keys.text.trim().isNotEmpty ? keys.text.trim() : (shortcut ?? '');
    final parts = value.toLowerCase().replaceAll('+', ' ').split(RegExp(r'\s+'))
        .where((key) => key.isNotEmpty).toList();
    if (parts.isEmpty || parts.length > 5 || parts.any((key) => key.length > 24)) {
      refresh('Adj meg 1–5 billentyűt.');
      return;
    }
    final id = 'control-${++sequence}';
    try {
      channel!.sendString(jsonEncode({'type': 'control_keys', 'id': id, 'keys': parts}));
      pendingControl.add(id);
      refresh('Billentyűkombináció küldése...');
      Timer(const Duration(seconds: 15), () {
        if (pendingControl.remove(id)) refresh('Nincs visszaigazolás a billentyűküldésre.');
      });
    } catch (error) {
      refresh('Billentyűküldési hiba: $error');
    }
  }

  void requestScreenPermission() {
    if (!localApproved || !remoteApproved || channel?.readyState != 'open' ||
        !remoteWindows || screenRequested || screenGranted) return;
    try {
      channel!.sendString(jsonEncode({'type': 'screenshot_permission_request'}));
      screenRequested = true;
      refresh('Várakozás a képernyőkép-engedélyre.');
    } catch (error) {
      refresh('A képernyőkép-engedélykérés sikertelen: $error');
    }
  }

  void requestScreen() {
    if (!localApproved || !remoteApproved || channel?.readyState != 'open' ||
        !screenGranted || screenId != null) return;
    final id = 'screen-${++sequence}';
    try {
      channel!.sendString(jsonEncode({'type': 'screenshot_capture', 'id': id}));
      screenId = id;
      screenSize = null;
      screenIndex = 0;
      screenReceived = 0;
      screenBuffer = BytesBuilder(copy: false);
      screenTimer = Timer(const Duration(seconds: 45), () {
        clearScreenTransfer();
        refresh('A képernyőkép-kérés időtúllépés miatt sikertelen.');
      });
      refresh('Képernyőkép kérése...');
    } catch (error) {
      refresh('A képernyőkép kérése sikertelen: $error');
    }
  }

  void clearScreenTransfer() {
    screenTimer?.cancel();
    screenTimer = null;
    screenId = null;
    screenSize = null;
    screenIndex = 0;
    screenReceived = 0;
    screenBuffer = BytesBuilder(copy: false);
  }

  void validateJpeg(Uint8List bytes) {
    if (bytes.length < 4 || bytes[0] != 0xff || bytes[1] != 0xd8) {
      throw const FormatException('Érvénytelen JPEG');
    }
    var offset = 2;
    while (offset + 3 < bytes.length) {
      if (bytes[offset++] != 0xff) throw const FormatException('Érvénytelen JPEG fejléc');
      while (offset < bytes.length && bytes[offset] == 0xff) { offset++; }
      if (offset >= bytes.length) break;
      final marker = bytes[offset++];
      if (marker == 0xda || marker == 0xd9) break;
      if (marker == 0x01 || (marker >= 0xd0 && marker <= 0xd7)) continue;
      if (offset + 1 >= bytes.length) break;
      final length = (bytes[offset] << 8) | bytes[offset + 1];
      if (length < 2 || offset + length > bytes.length) break;
      if ((marker >= 0xc0 && marker <= 0xc3) ||
          (marker >= 0xc5 && marker <= 0xc7) ||
          (marker >= 0xc9 && marker <= 0xcb) ||
          (marker >= 0xcd && marker <= 0xcf)) {
        if (length < 8) break;
        final height = (bytes[offset + 3] << 8) | bytes[offset + 4];
        final width = (bytes[offset + 5] << 8) | bytes[offset + 6];
        if (width == 0 || height == 0 || width * height > 40000000) break;
        return;
      }
      offset += length;
    }
    throw const FormatException('Érvénytelen vagy túl nagy JPEG');
  }

  void handleScreenshot(Map<String, dynamic> data, html.RtcDataChannel dataChannel) {
    final type = data['type'];
    if (type == 'screenshot_permission_request') {
      dataChannel.sendString(jsonEncode({'type': 'screenshot_permission_denied'}));
    } else if ((type == 'screenshot_permission_granted' || type == 'screenshot_permission_denied')
        && screenRequested) {
      screenRequested = false;
      screenGranted = type == 'screenshot_permission_granted';
      refresh(screenGranted ? 'A partner engedélyezte a képernyőképeket.' :
          'A partner elutasította a képernyőképeket.');
    } else if (type == 'screenshot_permission_revoked' && screenGranted) {
      screenGranted = false;
      clearScreenTransfer();
      refresh('A partner visszavonta a képernyőkép-engedélyt.');
    } else if (const {'screenshot_begin', 'screenshot_chunk', 'screenshot_end', 'screenshot_error'}.contains(type)) {
      if (screenId == null || data['id'] != screenId) {
        refresh('Váratlan képernyőkép-üzenet érkezett.');
        return;
      }
      if (type == 'screenshot_error') {
        clearScreenTransfer();
        refresh('Képernyőkép-hiba: ${data['error'] ?? 'ismeretlen hiba'}');
      } else if (type == 'screenshot_begin') {
        final size = data['size'];
        if (screenSize != null || size is! int || size < 1 || size > 8388608) {
          throw const FormatException('Érvénytelen képernyőképméret');
        }
        screenSize = size;
      } else if (type == 'screenshot_chunk') {
        final raw = data['data'];
        if (screenSize == null || data['index'] is! int || data['index'] != screenIndex ||
            raw is! String || raw.length > 10924) {
          throw const FormatException('Érvénytelen képernyőképrészlet');
        }
        final bytes = base64Decode(raw);
        if (bytes.isEmpty || bytes.length > 8192 || screenReceived + bytes.length > screenSize!) {
          throw const FormatException('Érvénytelen képernyőképrészlet');
        }
        screenBuffer.add(bytes);
        screenReceived += bytes.length;
        screenIndex++;
      } else {
        if (screenSize == null || screenReceived != screenSize) {
          throw const FormatException('Hiányos képernyőkép');
        }
        final image = screenBuffer.takeBytes();
        validateJpeg(image);
        clearScreenTransfer();
        screenImage = image;
        refresh('Képernyőkép megérkezett.');
      }
    } else {
      throw const FormatException('Váratlan képernyőkép-üzenet');
    }
  }

  String timestamp() {
    final now = DateTime.now();
    return '[${now.hour.toString().padLeft(2, '0')}:${now.minute.toString().padLeft(2, '0')}]';
  }

  void rejectPeer() {
    final peer = remoteId;
    if (peer != null && socket?.readyState == html.WebSocket.OPEN) {
      try {
        signal('reject', peer, {});
      } catch (error) {
        resetPeer('A kapcsolat lezárult, de a visszautasítás nem küldhető: $error');
        return;
      }
    }
    resetPeer('Kapcsolat elutasítva.');
  }

  void resetPeer(String reason) {
    generation++;
    connectionTimer?.cancel();
    connectionTimer = null;
    final oldChannel = channel;
    final oldPc = pc;
    channel = null;
    pc = null;
    remoteId = null;
    remoteName = null;
    verification = null;
    localApproved = false;
    remoteApproved = false;
    remoteWindows = false;
    controlRequested = false;
    controlGranted = false;
    screenRequested = false;
    screenGranted = false;
    clearScreenTransfer();
    if (easyResponse != null && !easyResponse!.isCompleted) {
      easyResponse!.completeError(StateError(reason));
    }
    easyIncoming = null;
    easyBuffer = null;
    easyOutgoing = null;
    easyTimer?.cancel();
    pendingControl.clear();
    for (final index in pending.values) {
      history[index] = history[index].replaceFirst('[küldés...]', '[sikertelen]');
    }
    pending.clear();
    for (final timer in pendingTimers.values) {
      timer.cancel();
    }
    pendingTimers.clear();
    oldChannel?.close();
    oldPc?.close();
    refresh(reason);
  }

  @override
  void dispose() {
    generation++;
    connectionTimer?.cancel();
    screenTimer?.cancel();
    easyTimer?.cancel();
    for (final timer in pendingTimers.values) {
      timer.cancel();
    }
    channel?.close();
    pc?.close();
    message.dispose();
    keys.dispose();
    mobileScroll.dispose();
    semantics.dispose();
    super.dispose();
  }

  Widget easyControls() {
    final open = channel?.readyState == 'open';
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const Text('Kód nélkül, csak megbízható hálózaton.',
          style: TextStyle(color: Color(0xff5f6368))),
      if (easyIncoming != null && easyBuffer == null)
        Text('${remoteName ?? 'Partner'}: ${easyIncoming!['name']} (${easyIncoming!['size']} bájt)'),
      Wrap(spacing: 8, runSpacing: 4, children: [
        ElevatedButton(
          onPressed: open && easyIncoming == null && easyOutgoing == null ? chooseEasyFile : null,
          child: const Text('EasyShare: fájl küldése')),
        if (easyIncoming != null && easyBuffer == null) ...[
          ElevatedButton(onPressed: () => answerEasy(true), child: const Text('Fájl elfogadása')),
          TextButton(onPressed: () => answerEasy(false), child: const Text('Fájl elutasítása')),
        ],
        if (easyDownload != null)
          ElevatedButton(onPressed: downloadEasy, child: const Text('Fájl letöltése')),
        if (easyDownload != null)
          TextButton(onPressed: () => setState(() {
            easyDownload = null;
            easyDownloadName = null;
          }), child: const Text('Fogadott fájl elvetése')),
      ]),
    ]);
  }

  Widget panel({required List<Widget> children}) => Semantics(
    container: true,
    explicitChildNodes: true,
    child: Container(
    padding: const EdgeInsets.all(20),
    decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xffe2e7ef))),
    child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min,
        children: children),
    ),
  );

  Widget sectionLabel(String text, [Color color = const Color(0xff1a73e8)]) =>
      Text(text, style: TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w700,
          letterSpacing: 1.1));

  Widget header() => Container(
    color: Colors.white,
    padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
    child: Row(children: [
      for (final color in const [Color(0xff4285f4), Color(0xffea4335),
          Color(0xfffbbc04), Color(0xff34a853)])
        Container(width: 10, height: 10, margin: const EdgeInsets.only(right: 4),
            decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
      const SizedBox(width: 8),
      const Text('LAN Chat Web', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
      const SizedBox(width: 12),
      const Expanded(child: Text('Helyi kapcsolatok', maxLines: 1, overflow: TextOverflow.ellipsis,
          style: TextStyle(color: Color(0xff5f6368), fontSize: 12))),
    ]),
  );

  Widget connectionPanel(bool connected) => panel(children: [
    sectionLabel('KAPCSOLAT'),
    const SizedBox(height: 8),
    const Text('Csatlakozás', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
    const SizedBox(height: 12),
    TextField(controller: name, enabled: socket == null, maxLength: 64,
        decoration: const InputDecoration(labelText: 'Felhasználónév')),
    ElevatedButton(onPressed: socket == null ? connectServer : null,
        child: const Text('Csatlakozás')),
    const SizedBox(height: 12),
    Container(width: double.infinity, padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(color: const Color(0xfff1f6fe), borderRadius: BorderRadius.circular(10)),
        child: Semantics(container: true, child: Text(status))),
    if (widget.owner.notices.isNotEmpty) ...[
      const SizedBox(height: 8),
      Text(widget.owner.notices.values.join('\n'), style: const TextStyle(color: Color(0xffa50e0e))),
    ],
    const SizedBox(height: 16),
    sectionLabel('PARTNER'),
    DropdownButton<String>(
      isExpanded: true, hint: const Text('Partner'), value: selected,
      items: [
        const DropdownMenuItem(value: roomKey, child: Text('Közös LAN-szoba')),
        ...peers.entries.map((entry) => DropdownMenuItem(
          value: entry.key, child: Text(entry.value, maxLines: 1,
              overflow: TextOverflow.ellipsis))),
      ],
      onChanged: connected || peers.isNotEmpty ? (value) => selected = value : null,
    ),
    if (pc == null && widget.peer != roomKey)
      ElevatedButton(onPressed: connected && selected != null ? startPeer : null,
          child: const Text('Kapcsolódás')),
    if (remoteId != null) ...[
      Text('Partner: $remoteName'),
      if (verification != null) ...[
        const SizedBox(height: 8),
        SelectionArea(child: Semantics(container: true, child: Text('Ellenőrzőkód: $verification',
            style: const TextStyle(fontWeight: FontWeight.w600)))),
        const Text('EasyShare-hez nem kell kód. A chathez és vezérléshez külön csatornán ellenőrizd!',
            style: TextStyle(fontSize: 12, color: Color(0xff5f6368))),
      ],
      Wrap(spacing: 8, runSpacing: 4, children: [
        if (!localApproved)
          ElevatedButton(
            onPressed: verification != null && channel?.readyState == 'open' ? approve : null,
            child: const Text('Kód egyezik, engedélyezem')),
        TextButton(onPressed: rejectPeer, child: const Text('Elutasítás / bontás')),
      ]),
    ],
    const SizedBox(height: 12),
    Container(padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(color: const Color(0xfffef7e0), borderRadius: BorderRadius.circular(10)),
        child: const Text('A közös szoba nem titkosított és nem hitelesített. Csak megbízható LAN-on használd.',
            style: TextStyle(fontSize: 12, color: Color(0xff7c4a03)))),
  ]);

  Widget windowsControls(bool canChat) => ExpansionTile(
    tilePadding: EdgeInsets.zero,
    title: const Text('Windows-műveletek', style: TextStyle(fontWeight: FontWeight.w600)),
    children: [
      Text(controlGranted ? 'A Windows-partner engedélyezte a vezérlést.' :
          'A billentyűvezérléshez külön fogadói engedély kell.'),
      ElevatedButton(onPressed: canChat && !controlRequested && !controlGranted ? requestControl : null,
          child: const Text('Vezérlés kérése')),
      TextField(controller: keys, enabled: canChat && controlGranted,
          decoration: const InputDecoration(labelText: 'Billentyűk (pl. ctrl c)')),
      Wrap(spacing: 8, runSpacing: 4, children: [
        DropdownButton<String>(
          hint: const Text('Shortcut'), value: shortcut,
          items: const [
            DropdownMenuItem(value: 'ctrl c', child: Text('Másolás')),
            DropdownMenuItem(value: 'ctrl v', child: Text('Beillesztés')),
            DropdownMenuItem(value: 'alt tab', child: Text('Ablakváltás')),
            DropdownMenuItem(value: 'win d', child: Text('Asztal')),
            DropdownMenuItem(value: 'ctrl shift esc', child: Text('Feladatkezelő')),
          ],
          onChanged: canChat && controlGranted ? (value) => setState(() {
            shortcut = value;
            keys.text = value ?? '';
          }) : null,
        ),
        ElevatedButton(onPressed: canChat && controlGranted ? sendKeys : null,
            child: const Text('Billentyűk küldése')),
      ]),
      Text(screenGranted ? 'A Windows-partner engedélyezte a képernyőképeket.' :
          'A képernyőképekhez külön fogadói engedély kell.'),
      Wrap(spacing: 8, runSpacing: 4, children: [
        ElevatedButton(onPressed: canChat && !screenRequested && !screenGranted
            ? requestScreenPermission : null, child: const Text('Képernyőkép-engedély kérése')),
        ElevatedButton(onPressed: canChat && screenGranted && screenId == null ? requestScreen : null,
            child: const Text('Képernyőkép kérése')),
      ]),
    ],
  );

  Widget toolsPanel(bool canChat) => panel(children: [
    sectionLabel('MEGOSZTÁS', const Color(0xff188038)),
    const SizedBox(height: 8),
    const Text('EasyShare', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
    const SizedBox(height: 8),
    if (widget.peer == roomKey)
      const Text('A közös szoba csak szöveges üzenetekhez használható.')
    else
      easyControls(),
    if (remoteId != null && remoteWindows) ...[
      const Divider(height: 32),
      windowsControls(canChat),
    ],
  ]);

  List<Widget> conversation() => [
    if (screenImage != null) ...[
      TextButton(onPressed: () => setState(() => screenImage = null),
          child: const Text('Képernyőkép törlése')),
      Image.memory(screenImage!, semanticLabel: 'Kapott képernyőkép',
          errorBuilder: (_, __, ___) => const Text('Nem jeleníthető meg a képernyőkép.')),
    ],
    if (history.isEmpty)
      const Padding(padding: EdgeInsets.symmetric(vertical: 20),
          child: Text('Itt jelennek meg az üzenetek.', style: TextStyle(color: Color(0xff5f6368)))),
    ...history.map((line) => Padding(padding: const EdgeInsets.only(bottom: 8),
        child: SelectionArea(child: Semantics(container: true, child: Text(line))))),
  ];

  Widget composer(bool canChat) => Row(children: [
    Expanded(child: TextField(controller: message, enabled: canChat, maxLength: 4096,
        onSubmitted: (_) => send(), decoration: const InputDecoration(labelText: 'Üzenet'))),
    const SizedBox(width: 8),
    ElevatedButton(onPressed: canChat ? send : null, child: const Text('Küldés')),
  ]);

  Widget mobileBody(bool connected, bool canChat) => Column(children: [
    header(),
    Expanded(child: ListView(controller: mobileScroll, padding: const EdgeInsets.all(12), children: [
      connectionPanel(connected),
      const SizedBox(height: 12),
      toolsPanel(canChat),
      const SizedBox(height: 12),
      panel(children: [
        sectionLabel('ÜZENETEK'),
        const SizedBox(height: 8),
        const Text('Beszélgetés', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
        ...conversation(),
      ]),
    ])),
    Container(color: Colors.white, padding: const EdgeInsets.fromLTRB(12, 8, 12, 4),
        child: composer(canChat)),
  ]);

  Widget desktopBody(bool connected, bool canChat) => Column(children: [
    header(),
    Expanded(child: Padding(padding: const EdgeInsets.all(16),
      child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        SizedBox(width: 300, child: SingleChildScrollView(child: connectionPanel(connected))),
        const SizedBox(width: 12),
        Expanded(child: Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(16),
              border: Border.all(color: const Color(0xffe2e7ef))),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            sectionLabel('ÜZENETEK'),
            const SizedBox(height: 8),
            const Text('Beszélgetés', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
            const SizedBox(height: 12),
            Expanded(child: Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(color: const Color(0xfff8fafd),
                  borderRadius: BorderRadius.circular(12)),
              child: ListView(children: conversation()),
            )),
            const SizedBox(height: 12),
            composer(canChat),
          ]),
        )),
        const SizedBox(width: 12),
        SizedBox(width: 300, child: SingleChildScrollView(child: toolsPanel(canChat))),
      ]),
    )),
  ]);

  @override
  Widget build(BuildContext context) {
    final connected = selfId != null;
    final canChat = widget.peer == roomKey
        ? connected && socket?.readyState == html.WebSocket.OPEN
        : localApproved && remoteApproved && channel?.readyState == 'open';
    final colors = ColorScheme.fromSeed(seedColor: const Color(0xff1a73e8),
        brightness: Brightness.light);
    final theme = ThemeData(
      useMaterial3: true, colorScheme: colors,
      scaffoldBackgroundColor: const Color(0xfff6f8fc),
      textTheme: ThemeData.light().textTheme.apply(bodyColor: const Color(0xff202124),
          displayColor: const Color(0xff202124)),
      inputDecorationTheme: InputDecorationTheme(
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        isDense: true,
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(style: ElevatedButton.styleFrom(
        foregroundColor: const Color(0xff1a73e8), backgroundColor: const Color(0xfff1f6fe),
        elevation: 0, shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      )),
    );
    return Theme(data: theme, child: Container(
      color: const Color(0xfff6f8fc),
      child: LayoutBuilder(builder: (context, constraints) =>
          constraints.maxWidth < 1000 ? mobileBody(connected, canChat) : desktopBody(connected, canChat)),
    ));
  }
}
