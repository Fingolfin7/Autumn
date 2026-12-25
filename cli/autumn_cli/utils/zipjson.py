"""The compressed export format: a JSON object with one key holding the zipped document."""

import base64
import json
import zlib
from typing import Any

ZIPJSON_KEY = "base64(zip(o))"


def json_unzip(document: Any) -> Any:
    """Unpack a compressed export; any other document comes back as is."""
    if not isinstance(document, dict) or set(document) != {ZIPJSON_KEY}:
        return document
    return json.loads(zlib.decompress(base64.b64decode(document[ZIPJSON_KEY])))
