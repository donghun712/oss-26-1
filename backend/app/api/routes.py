import ipaddress
import re
import socket
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, HTTPException, Query

from app.core.settings import settings

router = APIRouter()


def _is_host_allowed(hostname: str) -> bool:
    host = hostname.lower()
    for allowed in settings.public_data_allowed_hosts:
        allowed_host = allowed.lower()
        if host == allowed_host or host.endswith(f'.{allowed_host}'):
            return True
    return False


def _is_public_ip(ip_value: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_value)
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _validate_public_data_url(target_url: str) -> None:
    parsed = urlparse(target_url)
    if parsed.scheme != 'https':
        raise HTTPException(status_code=400, detail='Only https URLs are allowed.')

    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(status_code=400, detail='A valid URL hostname is required.')

    if not _is_host_allowed(hostname):
        allowed = ', '.join(settings.public_data_allowed_hosts)
        raise HTTPException(status_code=400, detail=f'Host is not allowed. Allowed hosts: {allowed}')

    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise HTTPException(status_code=400, detail=f'Failed to resolve host DNS: {exc}') from exc

    for info in addr_infos:
        resolved_ip = info[4][0]
        if not _is_public_ip(resolved_ip):
            raise HTTPException(status_code=400, detail='Requests to private/local network addresses are blocked.')


def _mask_sensitive_preview(text: str) -> str:
    preview = text[:500]
    if settings.public_data_api_key:
        preview = preview.replace(settings.public_data_api_key, '***')
    preview = re.sub(r'(?i)(serviceKey=)[^&\s"]+', r'\1***', preview)
    preview = re.sub(r'(?i)("serviceKey"\s*:\s*")[^"]+(")', r'\1***\2', preview)
    preview = re.sub(r"(?i)('serviceKey'\s*:\s*')[^']+(')", r'\1***\2', preview)
    return preview


@router.get('/health')
def health_check() -> dict[str, object]:
    return {
        'status': 'ok',
        'public_data_api_key_configured': bool(settings.public_data_api_key),
        'public_data_allowed_hosts': settings.public_data_allowed_hosts,
    }


@router.get('/public-data/ping')
def public_data_ping(url: str = Query(..., description='Request URL from the public data portal documentation')) -> dict[str, object]:
    if not settings.public_data_api_key:
        raise HTTPException(status_code=400, detail='PUBLIC_DATA_API_KEY is not configured.')

    _validate_public_data_url(url)

    params = {
        'serviceKey': settings.public_data_api_key,
        'pageNo': 1,
        'numOfRows': 1,
        'type': 'json',
    }

    try:
        response = requests.get(url, params=params, timeout=10, allow_redirects=False)
        if response.is_redirect:
            raise HTTPException(status_code=502, detail='Redirect responses are not allowed.')
        response.raise_for_status()
    except HTTPException:
        raise
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f'Public data API request failed: {exc}') from exc

    return {
        'status_code': response.status_code,
        'ok': response.ok,
        'response_preview': _mask_sensitive_preview(response.text),
    }
