"""Pure input parsing shared by Discord forms, compatibility commands and tools."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import re
import unicodedata

from src.life_store import LifeError, TZ, now, iso, parse_time


def clean(value):
    return unicodedata.normalize('NFKC', str(value)).strip()


def member_refs(value, members, actor=None):
    """Resolve exact registered aliases, names, mentions or IDs, never fuzzy guesses."""
    active = [m for m in members if m.get('active', True)]
    by_id = {str(m['id']): m for m in active}
    if isinstance(value, str):
        raw = clean(value)
        if raw.startswith('['):
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                raise LifeError('成員格式無法解析，請使用成員選單或以逗號分隔稱呼。')
        else:
            value = re.split(r'[,，、;；\n\r]+', raw)
    if not isinstance(value, (list, tuple)):
        raise LifeError('請選擇分攤成員。')
    result = []
    for ref in value:
        if isinstance(ref, bool) or not isinstance(ref, (str, int)):
            raise LifeError('成員必須使用稱呼、標註或完整的使用者 ID，不能用浮點數。')
        token = clean(ref).strip('`"\' ')
        if not token:
            continue
        mention = re.fullmatch(r'<@!?(\d+)>', token)
        if mention:
            token = mention[1]
        if token in ('我', '自己', '本人', 'me', 'myself') and actor is not None:
            token = str(actor)
        if token in by_id:
            resolved = token
        else:
            label = token.lstrip('@').casefold()
            # The configured household alias has priority over mutable display names.
            matches = {str(m['id']) for m in active
                       if clean(m.get('alias') or m.get('role') or '').casefold() == label}
            if not matches:
                matches = {str(m['id']) for m in active
                           if label in {clean(m.get('name', '')).casefold(),
                                        clean(m.get('display_name', '')).casefold()}}
            if len(matches) > 1:
                raise LifeError(f'「{token}」對應不只一位成員，請從成員選單選取帳號。')
            if not matches:
                names = '、'.join(str(m.get('alias') or m.get('role') or m.get('display_name') or m.get('name'))
                                 for m in active)
                raise LifeError(f'無法將成員參照「{token[:80]}」對應到有效名冊。可選成員：{names or "尚無成員"}。')
            resolved = next(iter(matches))
        if resolved not in result:
            result.append(resolved)
    if not result:
        raise LifeError('請至少選擇一位分攤成員，並包含付款人。')
    return result


def chinese_number(value):
    if value.isdecimal():
        return int(value)
    digits = {'零': 0, '〇': 0, '一': 1, '二': 2, '兩': 2, '三': 3, '四': 4,
              '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    if value in digits:
        return digits[value]
    if '十' in value:
        a, b = value.split('十', 1)
        return digits.get(a, 1) * 10 + digits.get(b, 0)
    raise LifeError('時間無法辨識，請使用例如「明天 18:00」。')


def deadline(value, reference=None, *, required=False):
    raw = clean(value or '')
    if raw.casefold() in ('', '不指定', '無', '沒有', 'none', 'off'):
        if required:
            raise LifeError('請填寫保存期限，例如「後天 18:00」或「2026/12/12」。')
        return ''
    ref = (reference or now()).astimezone(TZ)
    try:
        # Date-only labels remain valid until the end of that local day.
        if re.fullmatch(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}', raw):
            date = datetime.strptime(raw.replace('/', '-'), '%Y-%m-%d').date()
            target = datetime.combine(date, datetime.min.time(), tzinfo=TZ).replace(hour=23, minute=59)
        else:
            relative = re.fullmatch(
                r'(今天|明天|後天|今晚|明晚)\s*(上午|下午|晚上|中午|凌晨|早上|傍晚)?\s*'
                r'([0-9零〇一二兩三四五六七八九十]{1,3})?\s*'
                r'(?:(?:[:：]([0-9]{1,2}))|(?:點(半|[0-9零〇一二兩三四五六七八九十]{1,3}分?)?))?\s*(?:前)?', raw)
            if relative:
                day, period, hour, minute, suffix = relative.groups()
                offset = {'今天': 0, '今晚': 0, '明天': 1, '明晚': 1, '後天': 2}[day]
                h = chinese_number(hour) if hour else 18
                m = int(minute) if minute is not None else (30 if suffix == '半' else chinese_number(suffix.rstrip('分')) if suffix else 0)
                if (period in ('下午', '晚上', '傍晚') or day in ('今晚', '明晚')) and h < 12:
                    h += 12
                if period == '中午' and h < 11:
                    h += 12
                if period in ('上午', '凌晨', '早上') and h == 12:
                    h = 0
                target = (ref + timedelta(days=offset)).replace(hour=h, minute=m, second=0, microsecond=0)
            else:
                normalized = raw.replace('/', '-').replace('年', '-').replace('月', '-').replace('日', '')
                target = parse_time(normalized).astimezone(TZ)
        if target <= ref:
            raise LifeError(f'時間必須在未來。目前台灣時間是 {ref:%Y/%m/%d %H:%M}，請重新選擇。')
        return iso(target)
    except LifeError:
        raise
    except (ValueError, TypeError, OverflowError):
        raise LifeError('時間無法辨識。請填「明天 18:00」「2026/12/12 18:00」。')


def relative_from_prompt(prompt, reference=None):
    match = re.search(r'(今天|明天|後天|今晚|明晚)\s*(上午|下午|晚上|中午|凌晨|早上|傍晚)?\s*'
                      r'[0-9零〇一二兩三四五六七八九十]{1,3}\s*(?:[:：][0-9]{1,2}|點(?:半|[0-9零〇一二兩三四五六七八九十]{1,3}分?)?)', prompt or '')
    return deadline(match[0], reference) if match else ''


def shopping_lines(value):
    if not isinstance(value, str) or len(value) > 4000:
        raise LifeError('採買清單請填文字，最多 4000 字。')
    lines = [x.strip(' -•*\t') for x in re.split(r'[\n,，、;；]+', clean(value)) if x.strip()]
    if not 1 <= len(lines) <= 20:
        raise LifeError('每次請填 1–20 個品項。')
    rows = []
    for line in lines:
        parts = [x.strip() for x in line.split('|')]
        if '|' in line and len(parts) != 3:
            raise LifeError('每列請用「雞蛋 | 2 | 盒」，或直接填「雞蛋2盒」。')
        if re.search(r'(?:-\s*\d+|\d+\.\d+)\s*[^\d\s|]+$', line):
            raise LifeError('採買數量須為正整數，請用「雞蛋2盒」。')
        if len(parts) == 3:
            name, number, unit = parts
            if not number.isdecimal():
                raise LifeError(f'「{name}」數量請填正整數。')
            qty = int(number)
        else:
            match = re.fullmatch(r'(.+?)\s*(\d+)\s*([^\d\s|]{1,8})', line)
            if match:
                name, number, unit = match.groups()
                qty = int(number)
            else:
                name, qty, unit = line, 1, '個'
        if not name.strip() or not unit.strip() or not 1 <= qty <= 100000 or len(unit) > 20:
            raise LifeError(f'採買品項「{line[:60]}」格式無效，請用「雞蛋 2 盒」。')
        rows.append({'title': '採買：' + name.strip(), 'kind': 'shopping', 'item': name.strip(),
                     'quantity': qty, 'unit': unit.strip()})
    return rows
