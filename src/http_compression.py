"""Negotiate compact transfers for large map and statistical API responses."""

import gzip

from flask import request


def compress_json(response):
    if (response.mimetype not in {"application/json", "application/geo+json"}
            or response.direct_passthrough or response.cache_control.no_transform
            or "Content-Encoding" in response.headers or response.status_code not in (200, 304)):
        return response
    response.vary.add("Accept-Encoding")
    # Both encodings represent the same data and share the conditional GET.
    tag, weak = response.get_etag()
    if tag and not weak:
        response.set_etag(tag, weak=True)
    if (response.status_code == 200 and (response.content_length or 0) >= 4096
            and request.accept_encodings.best_match(["gzip", "identity"]) == "gzip"):
        response.set_data(gzip.compress(response.get_data(), compresslevel=1, mtime=0))
        response.headers["Content-Encoding"] = "gzip"
    return response
