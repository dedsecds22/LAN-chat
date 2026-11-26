"""Wire format shared by the new LAN chat clients."""

import json
import uuid

DISCOVERY_PORT = 1235
CHAT_PORT = 1234
VERSION = 1
MAX_MESSAGE_BYTES = 65536
MAX_TEXT_LENGTH = 4096
MAX_NAME_LENGTH = 64


class ProtocolError(ValueError):
    pass


def new_id():
    return uuid.uuid4().hex


def _identifier(value):
    if not isinstance(value, str) or len(value) != 32:
        raise ProtocolError("Invalid identifier")
    try:
        parsed = uuid.UUID(hex=value)
    except ValueError as exc:
        raise ProtocolError("Invalid identifier") from exc
    if parsed.hex != value:
        raise ProtocolError("Invalid identifier")
    return value


def _text(value, maximum, field):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ProtocolError(f"Invalid {field}")
    return value


def validate(message):
    if not isinstance(message, dict) or type(message.get("version")) is not int:
        raise ProtocolError("Invalid message")
    if message["version"] != VERSION:
        raise ProtocolError("Unsupported protocol version")
    kind = message.get("type")
    if kind == "hello":
        _identifier(message.get("peer_id"))
        _text(message.get("name"), MAX_NAME_LENGTH, "name")
        port = message.get("port")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ProtocolError("Invalid port")
        if "reply" in message and type(message["reply"]) is not bool:
            raise ProtocolError("Invalid discovery reply flag")
    elif kind == "chat":
        _identifier(message.get("peer_id"))
        _identifier(message.get("message_id"))
        _text(message.get("name"), MAX_NAME_LENGTH, "name")
        _text(message.get("text"), MAX_TEXT_LENGTH, "text")
    elif kind == "ack":
        _identifier(message.get("message_id"))
    elif kind in ("rtc_offer", "rtc_answer"):
        _identifier(message.get("peer_id"))
        _text(message.get("sdp"), 60000, "SDP")
    elif kind == "rtc_reject":
        _identifier(message.get("peer_id"))
    else:
        raise ProtocolError("Unknown message type")
    return message


def encode(message):
    validate(message)
    try:
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, UnicodeEncodeError) as exc:
        raise ProtocolError("Message cannot be encoded") from exc
    if len(data) > MAX_MESSAGE_BYTES:
        raise ProtocolError("Message is too large")
    return data + b"\n"


def decode(data):
    if not isinstance(data, bytes) or len(data) > MAX_MESSAGE_BYTES:
        raise ProtocolError("Invalid message size")
    try:
        message = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Invalid JSON") from exc
    return validate(message)
