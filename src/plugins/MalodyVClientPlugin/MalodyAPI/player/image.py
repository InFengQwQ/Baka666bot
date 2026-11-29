"""玩家头像上传 API"""
from ..core import _upload, DEFAULT_TIMEOUT


def upload_avatar(image_data: bytes, filename: str, access_token: str, uid: str, timeout: int = None) -> dict:
    import time
    timeout = timeout or DEFAULT_TIMEOUT
    params = {"key": access_token, "uid": uid, "t": int(time.time())}
    files = {"file": (filename, image_data, "image/png")}
    return _upload("player/image", params, files, timeout=timeout)
