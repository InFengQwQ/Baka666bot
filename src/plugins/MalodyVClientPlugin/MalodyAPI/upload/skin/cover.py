"""皮肤封面上传 API"""
from ...core import STORE_API, _upload, DEFAULT_TIMEOUT


def upload_skin_cover(store_token: str, uid: str, skin_id: str, image_data: bytes, filename: str = "cover.png", timeout: int = None) -> dict:
    import time
    timeout = timeout or DEFAULT_TIMEOUT
    params = {"api": STORE_API, "uid": uid, "key": store_token, "id": skin_id, "t": int(time.time())}
    files = {"file": (filename, image_data, "image/png")}
    return _upload("upload/skin/cover", params, files, timeout=timeout)
