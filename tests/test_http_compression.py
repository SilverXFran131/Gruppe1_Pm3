import gzip

from flask import Flask, Response, request

from src.http_compression import compress_json


def test_map_responses_share_conditional_etag_across_encodings():
    app = Flask(__name__)
    app.after_request(compress_json)
    payload = b'{"value":"' + b"a" * 4500 + b'"}'

    @app.get("/map")
    def map_data():
        response = Response(payload, mimetype="application/geo+json")
        response.add_etag()
        return response.make_conditional(request)

    client = app.test_client()
    identity = client.get("/map", headers={"Accept-Encoding": "gzip;q=0"})
    compressed = client.get("/map", headers={"Accept-Encoding": "gzip"})
    assert identity.data == payload
    assert "Content-Encoding" not in identity.headers
    assert compressed.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(compressed.data) == payload
    assert compressed.content_length == len(compressed.data) < len(payload)
    assert compressed.get_etag() == identity.get_etag()
    assert compressed.get_etag()[1] is True
    assert "Accept-Encoding" in compressed.vary
    cached = client.get("/map", headers={"If-None-Match": compressed.headers["ETag"]})
    assert cached.status_code == 304
    assert cached.data == b""
    assert "Accept-Encoding" in cached.vary


def test_tiny_and_no_transform_responses_keep_their_representation():
    app = Flask(__name__)
    with app.test_request_context(headers={"Accept-Encoding": "gzip"}):
        large = Response(b"x" * 5000, mimetype="application/json")
        large.cache_control.no_transform = True
        for response in (large, Response("{}", mimetype="application/json")):
            original = response.data
            assert compress_json(response).data == original
            assert "Content-Encoding" not in response.headers
