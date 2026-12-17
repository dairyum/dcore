"""Validate exactly what an editor previews instead of silently truncating it."""
from urllib.parse import urlsplit
from datetime import datetime, timezone


def text_length(value):
    return len(value.encode('utf-16-le')) // 2


def _text(value, maximum, label):
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text.')
    if text_length(value) > maximum:
        raise ValueError(f'{label} exceeds {maximum} characters.')
    return value


def _url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('Invalid URL.')
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Use a valid http or https URL.')
    return value


def normalize_embed(source):
    if not isinstance(source, dict):
        raise ValueError('Embed must be an object.')
    result = {}
    total = 0
    for key, maximum in (('title', 256), ('description', 4096)):
        if source.get(key):
            result[key] = _text(source[key], maximum, key.title())
            total += text_length(result[key])
    if source.get('url'):
        result['url'] = _url(source['url'])
    color = source.get('color', 0x00F0FF)
    if type(color) is not int or not 0 <= color <= 0xFFFFFF:
        raise ValueError('Invalid embed color.')
    result['color'] = color
    if source.get('timestamp'):
        stamp = source['timestamp']
        if stamp is True:
            result['timestamp'] = datetime.now(timezone.utc).isoformat()
        elif isinstance(stamp, str):
            try:
                parsed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                result['timestamp'] = (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).isoformat()
            except ValueError as exc:
                raise ValueError('Invalid embed timestamp.') from exc
        else:
            raise ValueError('Invalid embed timestamp.')
    for key in ('thumbnail', 'image'):
        data = source.get(key) or {}
        if not isinstance(data, dict):
            raise ValueError(f'Invalid {key}.')
        if data.get('url'):
            result[key] = {'url': _url(data['url'])}
    for key, text_key, maximum in (('author', 'name', 256), ('footer', 'text', 2048)):
        data = source.get(key) or {}
        if not isinstance(data, dict):
            raise ValueError(f'Invalid {key}.')
        if data.get(text_key):
            value = _text(data[text_key], maximum, key.title())
            total += text_length(value)
            result[key] = {text_key: value}
            for url_key in ('icon_url', 'url') if key == 'author' else ('icon_url',):
                if data.get(url_key):
                    result[key][url_key] = _url(data[url_key])
    fields = source.get('fields') or []
    if not isinstance(fields, list) or len(fields) > 25:
        raise ValueError('An embed supports up to 25 fields.')
    if fields:
        result['fields'] = []
        for field in fields:
            if not isinstance(field, dict):
                raise ValueError('Invalid embed field.')
            name = _text(field.get('name') or '\u200b', 256, 'Field name')
            value = _text(field.get('value') or '\u200b', 1024, 'Field value')
            total += text_length(name) + text_length(value)
            result['fields'].append({'name': name, 'value': value, 'inline': bool(field.get('inline', False))})
    if total > 6000:
        raise ValueError('Embed text exceeds the combined 6,000-character limit.')
    if not any(key in result for key in ('title', 'description', 'fields', 'image', 'thumbnail', 'author', 'footer')):
        raise ValueError('Your embed is empty.')
    return result
