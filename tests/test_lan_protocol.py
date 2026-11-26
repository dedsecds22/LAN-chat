import unittest

from lan_protocol import MAX_MESSAGE_BYTES, ProtocolError, decode, encode, new_id


class ProtocolTests(unittest.TestCase):
    def test_chat_round_trip(self):
        message = {
            "version": 1, "type": "chat", "peer_id": new_id(),
            "message_id": new_id(), "name": "Árvíz", "text": "Szia!",
        }
        self.assertEqual(decode(encode(message).rstrip(b"\n")), message)

    def test_rejects_bad_messages(self):
        for data in (
            b"not-json",
            b'{"version":true,"type":"ack"}',
            b'{"version":2,"type":"ack","message_id":"x"}',
            b'{"version":1,"type":"ack","message_id":"x"}',
            b"x" * (MAX_MESSAGE_BYTES + 1),
        ):
            with self.subTest(data=data[:30]), self.assertRaises(ProtocolError):
                decode(data)

    def test_discovery_validates_port(self):
        message = {"version": 1, "type": "hello", "peer_id": new_id(),
                   "name": "Alice", "port": True}
        with self.assertRaises(ProtocolError):
            encode(message)

    def test_discovery_rejects_invalid_reply_flag(self):
        message = {"version": 1, "type": "hello", "peer_id": new_id(),
                   "name": "Alice", "port": 1234, "reply": "true"}
        with self.assertRaises(ProtocolError):
            encode(message)


if __name__ == "__main__":
    unittest.main()
