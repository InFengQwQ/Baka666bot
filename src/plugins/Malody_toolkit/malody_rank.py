from src.plugin_runtime import (
    fetch_malody_webpage,
    required_malody_account,
    malody_web_cookies,
)
from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, Event, MessageSegment
from nonebot.params import CommandArg
from nonebot.adapters import Message
import asyncio
import time
import httpx
import re
from bs4 import BeautifulSoup
from nonebot.log import logger
from .malody_rank_draw import draw_malody_rank


rank_cmd = on_command("rank", priority=10, block=True)

async def fetch_chart_page(cid: int) -> dict:
    url = f"https://m.mugzone.net/chart/{cid}"
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Cookie": "; ".join(
            f"{key}={value}"
            for key, value in (await malody_web_cookies()).items()
        ),
    }
    result = {
        "cover_url": "", "title": "", "artist": "", "creator": "", "mode_text": "",
        "level": "", "sid": "", "length": "", "bpm": "", "web_records": []
    }
    try:
        resp = await fetch_malody_webpage(url, headers=headers, timeout=15)
        if resp is None:
            async with httpx.AsyncClient(verify=False) as client:
                resp = await client.get(url, headers=headers, timeout=15)
        elif resp.status_code >= 400:
            return result
        if resp.status_code != 200:
            return result
        soup = BeautifulSoup(resp.text, 'lxml')
        og = soup.find('meta', property='og:image')
        if og and og.get('content'):
            result['cover_url'] = og['content']
        if not result['cover_url']:
            cover_div = soup.select_one('.coverb .cover')
            if cover_div and cover_div.get('style'):
                match = re.search(r'url\(([^)]+)\)', cover_div.get('style'))
                if match:
                    result['cover_url'] = match.group(1).strip('"\'')
        if not result['cover_url']:
            result['cover_url'] = f"http://cni.machart.top/cover/{cid}!small"

        title_h2 = soup.find('h2', class_='title')
        if title_h2:
            for emphasis in title_h2.find_all('em'):
                emphasis.decompose()
            artist_span = title_h2.find('span', class_='artist')
            if artist_span:
                result['artist'] = artist_span.get_text(strip=True)
                artist_span.decompose()
            result['title'] = title_h2.get_text(strip=True).strip('- ')

        mode_h2 = soup.find('h2', class_='mode')
        if mode_h2:
            image = mode_h2.find('img')
            if image:
                result['mode_img'] = image.get('src', '')
            span = mode_h2.find('span')
            if span:
                result['mode_text'] = span.get_text(strip=True)
            creator_link = mode_h2.find('a')
            if creator_link:
                result['creator'] = creator_link.get_text(strip=True)

        subtitle = soup.find('h2', class_='sub')
        if subtitle:
            for label in subtitle.find_all('label'):
                name = label.get_text(strip=True)
                value = label.find_next_sibling('span')
                if not value:
                    continue
                if 'ID' in name:
                    result['sid'] = value.get_text(strip=True)
                elif '长度' in name:
                    result['length'] = value.get_text(strip=True)
                elif 'BPM' in name:
                    result['bpm'] = value.get_text(strip=True)

        listing = soup.select_one('ul.list')
        if listing:
            for item in listing.find_all('li'):
                record = {}
                title = item.get('title', '')
                parts = title.split('/')
                if len(parts) == 4:
                    record['best'], record['cool'], record['good'], record['miss'] = parts
                rank_image = item.select_one('span.rank img')
                record['avatar_url'] = rank_image.get('src', '') if rank_image else ''
                name_link = item.select_one('span.name a')
                if name_link:
                    record['username'] = name_link.get_text(strip=True)
                    match = re.search(r'/user/(\d+)', name_link.get('href', ''))
                    record['uid'] = match.group(1) if match else ''
                else:
                    record['username'] = 'Unknown'
                score = item.select_one('span.score')
                record['score'] = score.get_text(strip=True) if score else '0'
                combo = item.select_one('span.combo')
                record['combo'] = combo.get_text(strip=True) if combo else '0'
                accuracy = item.select_one('span.acc')
                if accuracy:
                    icon = accuracy.find('i')
                    classes = icon.get('class', []) if icon else []
                    record['acc_color'] = next(
                        (name for name in classes if name.startswith('color-')),
                        '',
                    )
                    value = accuracy.find('em')
                    record['acc'] = value.get_text(strip=True).replace('%', '') if value else '0'
                else:
                    record['acc'] = '0'
                    record['acc_color'] = ''
                modifier = item.select_one('span.mod')
                record['mod_icons'] = [
                    name
                    for icon in (modifier.find_all('i') if modifier else [])
                    for name in icon.get('class', [])
                    if name.startswith('g_mod_')
                ]
                timestamp = item.select_one('span.time')
                record['time'] = timestamp.get_text(strip=True) if timestamp else ''
                result['web_records'].append(record)
    except Exception as e:
        logger.error(f"网页解析错误: {e}")
    return result

async def fetch_chart_ranking(cid: int, mode: int = 0):
    account_uid, account_key = await required_malody_account()
    from src.plugins.MalodyVClientPlugin.MalodyAPI.core import _get

    response = await asyncio.to_thread(
        _get,
        "ranking/list",
        {"cid": cid, "mode": mode, "from": 0},
        access_token=account_key,
        uid=account_uid,
        timeout=15,
    )
    return response.get("data")

@rank_cmd.handle()
async def handle_rank(bot: Bot, event: Event, args: Message = CommandArg()):
    plain = args.extract_plain_text().strip().split()
    if not plain:
        await rank_cmd.finish("格式：/rank c<cid> [mode(0-7)]")
        return
    cid_str = plain[0][1:] if plain[0].lower().startswith('c') else plain[0]
    if not cid_str.isdigit():
        await rank_cmd.finish("请输入有效谱面ID")
        return
    cid = int(cid_str)
    mode = plain[1] if len(plain) > 1 and plain[1].isdigit() and len(plain[1]) == 1 else "0"
    mode_name = {"0":"Key","1":"Step","2":"DJ","3":"Catch","4":"Pad","5":"Taiko","6":"Ring","7":"Slide"}.get(mode, f"Mode {mode}")

    page = await fetch_chart_page(cid)
    api = await fetch_chart_ranking(cid, int(mode))
    if not page['web_records'] and not api:
        await rank_cmd.finish("无数据")
        return

    merged, api_map = [], {}
    if api:
        for r in api: api_map[r["ranking"]] = r
    for i, web in enumerate(page['web_records']):
        rank = i + 1
        api_r = api_map.get(rank)
        if api_r:
            merged.append({
                "uid": api_r.get("uid", web.get("uid","")),
                "username": api_r.get("username", web.get("username")),
                "avatar_url": web.get("avatar_url") or f"https://cni.machart.top/avatar/{api_r.get('uid')}!avatar",
                "score": api_r.get("score",0), "acc": api_r.get("acc",0), "combo": api_r.get("combo",0),
                "best": api_r.get("best"), "cool": api_r.get("cool"), "good": api_r.get("good"), "miss": api_r.get("miss"),
                "fc": api_r.get("fc",False),
                "mod_icons": web.get("mod_icons",[]),
                "time": web.get("time",""),
                "acc_color": web.get("acc_color",""),
                "ranking": rank
            })
        else:
            merged.append({
                "uid": web.get("uid",""), "username": web.get("username","?"),
                "avatar_url": web.get("avatar_url",""),
                "score": int(web.get("score","0").replace(',','')) if web.get("score") else 0,
                "acc": float(web.get("acc","0")), "combo": int(web.get("combo","0")),
                "best": None, "cool": None, "good": None, "miss": None, "fc": None,
                "mod_icons": web.get("mod_icons",[]),
                "time": web.get("time",""),
                "acc_color": web.get("acc_color",""),
                "ranking": rank
            })
    info = {
        "title": page.get("title",""), "artist": page.get("artist",""),
        "creator": page.get("creator",""), "mode_text": page.get("mode_text", mode_name),
        "level": page.get("level",""), "length": page.get("length",""), "bpm": page.get("bpm",""),
        "sid": page.get("sid",""), "cid": cid, "cover_url": page["cover_url"]
    }
    try:
        img = await draw_malody_rank(info, mode_name, merged)
        await rank_cmd.send(MessageSegment.image(img))
    except Exception as e:
        logger.error(f"绘图失败: {e}")
        await rank_cmd.finish("图片生成失败，检查后台日志。")
