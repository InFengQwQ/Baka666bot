"""歌曲封面上传 API"""
from ...core import _upload, DEFAULT_TIMEOUT


def upload_song_cover(access_token: str, uid: str, sid: str, image_data: bytes, filename: str = "cover.png", timeout: int = None) -> dict:
    import time
    timeout = timeout or DEFAULT_TIMEOUT
    params = {"key": access_token, "uid": uid, "sid": sid, "t": int(time.time())}
    files = {"file": (filename, image_data, "image/png")}
    return _upload("community/song/cover", params, files, timeout=timeout)
