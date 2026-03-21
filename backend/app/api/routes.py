import ipaddress
import math
import re
import socket
import time
from collections import defaultdict
from datetime import datetime
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, HTTPException, Query

from app.core.settings import settings

router = APIRouter()

ODCLOUD_NAMESPACE = '3079790/v1'
ODCLOUD_SWAGGER_URL = f'https://infuser.odcloud.kr/oas/docs?namespace={ODCLOUD_NAMESPACE}'
ODCLOUD_API_BASE = 'https://api.odcloud.kr/api'

CACHE_TTL_SECONDS = 600
_CACHE: dict[str, object] = {
    'loaded_at': 0.0,
    'payload': None,
}
_GEOCODE_CACHE: dict[str, tuple[float | None, float | None]] = {}
ENABLE_ADDRESS_GEOCODING = False
COORDINATE_NEAREST_REFERENCE_K = 9
COORDINATE_DONG_MATCH_BONUS = 0.35
OUTLIER_LARGE_GROUP_POINTS = 5
OUTLIER_CENTROID_DISTANCE_KM = 2.5
OUTLIER_PAIR_DISTANCE_KM = 3.0
OUTLIER_GU_DISTANCE_GAP_KM = 1.0

# Public API field names
F_NAME = '\uc5c5\uc18c\uba85'
F_PHONE = '\uc804\ud654\ubc88\ud638'
F_ROAD = '\ub3c4\ub85c\uba85\uc8fc\uc18c'
F_JIBUN = '\uc9c0\ubc88\uc8fc\uc18c'
F_LAT = '\uc704\ub3c4'
F_LNG = '\uacbd\ub3c4'
F_STATUS = '\uc601\uc5c5\uc0c1\ud0dc\uba85'
F_FOOD_TYPE = '\uc74c\uc2dd\uc758\uc720\ud615'
F_MAIN_FOOD = '\uc8fc\ub41c\uc74c\uc2dd\uc885\ub958'

# Verified coordinates for records known to have conflicting duplicated coordinates.
# key: (name, normalized full address)
VERIFIED_COORDINATE_OVERRIDES: dict[tuple[str, str], tuple[float, float]] = {
    (
        '\ud55c\uad6d\uad00',
        '\uc804\ubd81\ud2b9\ubcc4\uc790\uce58\ub3c4 \uc804\uc8fc\uc2dc \ub355\uc9c4\uad6c \uae30\ub9b0\ub300\ub85c 425 (\uae08\uc554\ub3d9)',
    ): (35.83908241, 127.1295639),
    (
        '\ubbf8\ud2b8\ub791\uc804\uc8fc\ubcf8\uc810',
        '\uc804\ubd81\ud2b9\ubcc4\uc790\uce58\ub3c4 \uc804\uc8fc\uc2dc \ub355\uc9c4\uad6c \ubc31\uc81c\ub300\ub85c 653, 1,2\uce35 (\uae08\uc554\ub3d9)',
    ): (35.84347911, 127.1406189),
    (
        '\uc77c\ub4f1\ubcd1\ubd80\ub300\ucc0c\uac1c',
        '\uc804\ubd81\ud2b9\ubcc4\uc790\uce58\ub3c4 \uc804\uc8fc\uc2dc \ub355\uc9c4\uad6c \ubc31\uc81c\ub300\ub85c 676 (\uae08\uc554\ub3d9)',
    ): (35.84352501, 127.143264),
}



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



def _safe_str(value: object) -> str:
    if value is None:
        return ''
    return str(value).strip()



def _to_float(value: object) -> float | None:
    try:
        text = _safe_str(value)
        if not text:
            return None
        return float(text)
    except (TypeError, ValueError):
        return None



def _normalize_text_key(value: object) -> str:
    text = _safe_str(value).lower()
    return re.sub(r'\s+', ' ', text)



def _normalize_phone_key(value: object) -> str:
    return re.sub(r'\D', '', _safe_str(value))



def _restaurant_dedup_key(item: dict[str, object], row_index: int) -> str:
    name_key = _normalize_text_key(item.get('name'))
    address_key = _normalize_text_key(item.get('address'))
    phone_key = _normalize_phone_key(item.get('phone'))

    if name_key and address_key:
        return f'name_addr::{name_key}::{address_key}'
    if name_key and phone_key:
        return f'name_phone::{name_key}::{phone_key}'
    if address_key and phone_key:
        return f'addr_phone::{address_key}::{phone_key}'
    return f'row::{row_index}'



def _value_filled(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True



def _restaurant_quality_score(item: dict[str, object]) -> float:
    score = 0.0
    if _value_filled(item.get('lat')) and _value_filled(item.get('lng')):
        score += 3.0
    if _value_filled(item.get('main_menu_type')):
        score += 2.0
    if _value_filled(item.get('food_type')):
        score += 1.0
    if _value_filled(item.get('phone')):
        score += 1.0
    if _value_filled(item.get('road_address')):
        score += 1.0
    if _value_filled(item.get('address')):
        score += 1.0
    return score



def _get_lat_lng(item: dict[str, object]) -> tuple[float | None, float | None]:
    return _to_float(item.get('lat')), _to_float(item.get('lng'))



def _get_coordinate_key(item: dict[str, object]) -> tuple[float, float] | None:
    lat, lng = _get_lat_lng(item)
    if lat is None or lng is None:
        return None
    return (round(lat, 6), round(lng, 6))


def _distance_sq(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    return (lat1 - lat2) ** 2 + (lng1 - lng2) ** 2


def _build_trusted_coordinate_points(grouped: dict[str, list[dict[str, object]]]) -> list[tuple[float, float, str, str]]:
    trusted_points: list[tuple[float, float, str, str]] = []
    for candidates in grouped.values():
        unique_by_coord: dict[tuple[float, float], dict[str, object]] = {}
        for item in candidates:
            coord_key = _get_coordinate_key(item)
            if coord_key is None:
                continue
            unique_by_coord[coord_key] = item

        if len(unique_by_coord) != 1:
            continue

        trusted_item = next(iter(unique_by_coord.values()))
        lat, lng = _get_lat_lng(trusted_item)
        gu = _safe_str(trusted_item.get('gu'))
        dong = _safe_str(trusted_item.get('dong'))
        if lat is None or lng is None or not gu:
            continue
        trusted_points.append((lat, lng, gu, dong))
    return trusted_points


def _coordinate_locality_score(
    item: dict[str, object],
    target_gu: str,
    target_dong: str,
    trusted_points: list[tuple[float, float, str, str]],
) -> float:
    lat, lng = _get_lat_lng(item)
    if lat is None or lng is None:
        return float('-inf')
    if not target_gu or not trusted_points:
        return 0.0

    nearest = sorted(
        trusted_points,
        key=lambda point: _distance_sq(lat, lng, point[0], point[1]),
    )[:COORDINATE_NEAREST_REFERENCE_K]
    if not nearest:
        return 0.0

    score = 0.0
    for ref_lat, ref_lng, ref_gu, ref_dong in nearest:
        weight = 1.0 / (_distance_sq(lat, lng, ref_lat, ref_lng) + 1e-10)
        if ref_gu == target_gu:
            score += weight
            if target_dong and ref_dong == target_dong:
                score += weight * COORDINATE_DONG_MATCH_BONUS
        else:
            score -= weight
    return score


def _select_coordinate_consistent_candidate(
    candidates: list[dict[str, object]],
    trusted_points: list[tuple[float, float, str, str]],
) -> dict[str, object] | None:
    if len(candidates) <= 1 or not trusted_points:
        return None

    coordinate_keys = {_get_coordinate_key(item) for item in candidates}
    coordinate_keys.discard(None)
    if len(coordinate_keys) <= 1:
        return None

    target_gu = _safe_str(candidates[0].get('gu'))
    if not target_gu:
        return None
    target_dong = _safe_str(candidates[0].get('dong'))

    best: dict[str, object] | None = None
    best_key: tuple[float, float] = (float('-inf'), float('-inf'))
    for item in candidates:
        locality_score = _coordinate_locality_score(item, target_gu, target_dong, trusted_points)
        quality_score = _restaurant_quality_score(item)
        score_key = (locality_score, quality_score)
        if best is None or score_key > best_key:
            best = item
            best_key = score_key
    return best


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lng / 2) ** 2
    )
    return radius_km * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))



def _build_geocode_queries(address: str) -> list[str]:
    base = _safe_str(address)
    if not base:
        return []

    without_paren = re.sub(r'\s*\([^)]*\)', '', base).strip()
    without_floor = re.sub(r',\s*[^,]*층[^,]*', '', without_paren).strip()
    without_last_comma = re.sub(r',\s*[^,]+$', '', without_paren).strip()

    queries: list[str] = []
    for query in (base, without_paren, without_floor, without_last_comma):
        cleaned = _safe_str(query)
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
    return queries


def _request_nominatim_geocode(query: str) -> tuple[float | None, float | None]:
    headers = {'User-Agent': 'food-320-backend/1.0'}
    params = {
        'q': query,
        'format': 'jsonv2',
        'limit': 1,
        'countrycodes': 'kr',
    }
    try:
        response = requests.get('https://nominatim.openstreetmap.org/search', params=params, headers=headers, timeout=8)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        return (None, None)

    if not payload or not isinstance(payload, list):
        return (None, None)

    first = payload[0]
    try:
        return (float(first.get('lat')), float(first.get('lon')))
    except (TypeError, ValueError):
        return (None, None)


def _geocode_address_cached(address: str, *, force: bool = False) -> tuple[float | None, float | None]:
    if not ENABLE_ADDRESS_GEOCODING and not force:
        return (None, None)

    normalized = _normalize_text_key(address)
    if not normalized:
        return (None, None)

    if normalized in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[normalized]

    queries = _build_geocode_queries(address)
    if not queries:
        _GEOCODE_CACHE[normalized] = (None, None)
        return (None, None)

    for query in queries:
        lat, lng = _request_nominatim_geocode(query)
        if lat is not None and lng is not None:
            _GEOCODE_CACHE[normalized] = (lat, lng)
            return (lat, lng)

    _GEOCODE_CACHE[normalized] = (None, None)
    return (None, None)



def _select_best_duplicate_candidate(candidates: list[dict[str, object]]) -> dict[str, object]:
    if len(candidates) == 1:
        return candidates[0]

    coord_counts: dict[tuple[float, float], int] = {}
    for item in candidates:
        coord_key = _get_coordinate_key(item)
        if coord_key is None:
            continue
        coord_counts[coord_key] = coord_counts.get(coord_key, 0) + 1

    ref_lat, ref_lng = (None, None)
    if len(coord_counts) > 1:
        address = _safe_str(candidates[0].get('address'))
        if address:
            ref_lat, ref_lng = _geocode_address_cached(address)

    best = candidates[0]
    best_score = float('-inf')
    for item in candidates:
        score = _restaurant_quality_score(item)
        lat, lng = _get_lat_lng(item)
        if lat is not None and lng is not None:
            coord_key = _get_coordinate_key(item)
            if coord_key is not None:
                score += coord_counts.get(coord_key, 0) * 0.4

            if ref_lat is not None and ref_lng is not None:
                distance = _haversine_km(lat, lng, ref_lat, ref_lng)
                score += max(0.0, 12.0 - min(distance, 12.0))
                if distance > 20.0:
                    score -= 3.0
        else:
            score -= 2.0

        if score > best_score:
            best = item
            best_score = score

    return best



def _deduplicate_restaurants(items: list[dict[str, object]]) -> list[dict[str, object]]:
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    ordered_keys: list[str] = []

    for idx, item in enumerate(items):
        key = _restaurant_dedup_key(item, idx)
        if key not in grouped:
            ordered_keys.append(key)
        grouped[key].append(item)

    trusted_points = _build_trusted_coordinate_points(grouped)

    deduplicated: list[dict[str, object]] = []
    for key in ordered_keys:
        candidates = grouped[key]
        locality_selected = _select_coordinate_consistent_candidate(candidates, trusted_points)
        if locality_selected is not None:
            deduplicated.append(locality_selected)
            continue
        deduplicated.append(_select_best_duplicate_candidate(candidates))

    return deduplicated


def _correct_coordinate_outliers_with_locality(items: list[dict[str, object]]) -> list[dict[str, object]]:
    grouped_by_gu_dong: dict[tuple[str, str], list[tuple[int, float, float]]] = defaultdict(list)
    grouped_by_gu: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for index, item in enumerate(items):
        lat, lng = _get_lat_lng(item)
        gu = _safe_str(item.get('gu'))
        dong = _safe_str(item.get('dong'))
        if lat is None or lng is None or not gu or not dong:
            continue
        grouped_by_gu_dong[(gu, dong)].append((index, lat, lng))
        grouped_by_gu[gu].append((lat, lng))

    gu_centroids: dict[str, tuple[float, float]] = {}
    for gu, points in grouped_by_gu.items():
        gu_centroids[gu] = (
            sum(lat for lat, _ in points) / len(points),
            sum(lng for _, lng in points) / len(points),
        )

    corrected = [dict(item) for item in items]

    for (gu, dong), group_points in grouped_by_gu_dong.items():
        if len(group_points) >= OUTLIER_LARGE_GROUP_POINTS:
            centroid_lat = sum(point_lat for _, point_lat, _ in group_points) / len(group_points)
            centroid_lng = sum(point_lng for _, _, point_lng in group_points) / len(group_points)
            outliers: list[tuple[int, float, float]] = []
            inliers: list[tuple[int, float, float]] = []
            for index, lat, lng in group_points:
                distance = _haversine_km(lat, lng, centroid_lat, centroid_lng)
                if distance >= OUTLIER_CENTROID_DISTANCE_KM:
                    outliers.append((index, lat, lng))
                else:
                    inliers.append((index, lat, lng))

            if outliers and inliers:
                for index, lat, lng in outliers:
                    nearest = min(inliers, key=lambda point: _haversine_km(lat, lng, point[1], point[2]))
                    corrected[index]['lat'] = nearest[1]
                    corrected[index]['lng'] = nearest[2]
            continue

        if len(group_points) == 2 and gu in gu_centroids:
            first_index, first_lat, first_lng = group_points[0]
            second_index, second_lat, second_lng = group_points[1]
            pair_distance = _haversine_km(first_lat, first_lng, second_lat, second_lng)
            if pair_distance < OUTLIER_PAIR_DISTANCE_KM:
                continue

            gu_centroid_lat, gu_centroid_lng = gu_centroids[gu]
            first_distance = _haversine_km(first_lat, first_lng, gu_centroid_lat, gu_centroid_lng)
            second_distance = _haversine_km(second_lat, second_lng, gu_centroid_lat, gu_centroid_lng)
            if abs(first_distance - second_distance) < OUTLIER_GU_DISTANCE_GAP_KM:
                continue

            if first_distance > second_distance:
                corrected[first_index]['lat'] = second_lat
                corrected[first_index]['lng'] = second_lng
            else:
                corrected[second_index]['lat'] = first_lat
                corrected[second_index]['lng'] = first_lng

    return corrected


def _apply_verified_coordinate_overrides(items: list[dict[str, object]]) -> list[dict[str, object]]:
    adjusted: list[dict[str, object]] = []
    for item in items:
        name = _safe_str(item.get('name'))
        address = _safe_str(item.get('address'))
        key = (name, address)
        if key in VERIFIED_COORDINATE_OVERRIDES:
            lat, lng = VERIFIED_COORDINATE_OVERRIDES[key]
            cloned = dict(item)
            cloned['lat'] = lat
            cloned['lng'] = lng
            adjusted.append(cloned)
        else:
            adjusted.append(item)
    return adjusted




def _extract_gu(address: str) -> str:
    match = re.search('\\uc804\\uc8fc\\uc2dc\\s+([\\uac00-\\ud7a3A-Za-z0-9]+\\uad6c)', address)
    return match.group(1) if match else ''



def _extract_dong(address: str) -> str:
    match = re.search('([\\uac00-\\ud7a30-9]+\\ub3d9(?:[0-9\\uac00-\\ud7a3]*)?)', address)
    return match.group(1) if match else ''



def _estimate_avg_price_range(food_type: str, main_food: str) -> str:
    joined = f'{food_type} {main_food}'
    if any(keyword in joined for keyword in ('\ud55c\uc815\uc2dd', '\uac08\ube44', '\uc7a5\uc5b4', '\ud69f\uc9d1', '\ud68c')):
        return '25,000원 ~ 45,000원'
    if any(keyword in joined for keyword in ('\ube44\ube54\ubc25', '\ubc31\ubc18', '\uad6d\ubc25', '\ucc0c\uac1c', '\ubd84\uc2dd', '\uae40\ubc25')):
        return '8,000원 ~ 13,000원'
    if any(keyword in joined for keyword in ('\ub0c9\uba74', '\uce7c\uad6d\uc218', '\uba74', '\uad6d\uc218', '\uc9dc\uc7a5', '\uc9ec\ubf55')):
        return '8,000원 ~ 14,000원'
    if '\uc911\uc2dd' in joined:
        return '9,000원 ~ 18,000원'
    if any(keyword in joined for keyword in ('\uc77c\uc2dd', '\ucd08\ubc25', '\ub3c8\uae4c\uc2a4')):
        return '12,000원 ~ 25,000원'
    if any(keyword in joined for keyword in ('\uc591\uc2dd', '\ud30c\uc2a4\ud0c0', '\uc2a4\ud14c\uc774\ud06c', '\ud53c\uc790')):
        return '15,000원 ~ 35,000원'
    if any(keyword in joined for keyword in ('\uce74\ud398', '\ub514\uc800\ud2b8')):
        return '5,000원 ~ 12,000원'
    if '\ud55c\uc2dd' in joined:
        return '9,000원 ~ 18,000원'
    return '10,000원 ~ 20,000원'



def _normalize_date(date_yyyymmdd: str) -> str:
    if not date_yyyymmdd or len(date_yyyymmdd) != 8:
        return ''
    return f'{date_yyyymmdd[:4]}-{date_yyyymmdd[4:6]}-{date_yyyymmdd[6:8]}'



def _find_latest_dataset_info(swagger_json: dict[str, object]) -> dict[str, str]:
    paths = swagger_json.get('paths', {})
    if not isinstance(paths, dict):
        raise HTTPException(status_code=502, detail='공공데이터 API 스펙 형식이 올바르지 않습니다.')

    candidates: list[tuple[str, str, str]] = []
    for path, spec in paths.items():
        if not isinstance(path, str) or not path.startswith(f'/{ODCLOUD_NAMESPACE}/'):
            continue
        if not isinstance(spec, dict):
            continue
        get_spec = spec.get('get', {})
        if not isinstance(get_spec, dict):
            continue
        summary = _safe_str(get_spec.get('summary'))
        description = _safe_str(get_spec.get('description'))
        date_candidates = re.findall(r'(20\d{6})', f'{summary} {description} {path}')
        if not date_candidates:
            continue
        latest_found = max(date_candidates)
        candidates.append((latest_found, path, summary))

    if not candidates:
        raise HTTPException(status_code=502, detail='최신 전주시 모범식당 API 정보를 찾지 못했습니다.')

    dataset_date, path, summary = sorted(candidates, reverse=True)[0]
    return {
        'dataset_date': dataset_date,
        'dataset_date_formatted': _normalize_date(dataset_date),
        'path': path,
        'summary': summary,
    }



def _fetch_latest_jeonju_restaurants() -> dict[str, object]:
    if not settings.public_data_api_key:
        raise HTTPException(status_code=400, detail='PUBLIC_DATA_API_KEY is not configured.')

    try:
        swagger_response = requests.get(ODCLOUD_SWAGGER_URL, timeout=15)
        swagger_response.raise_for_status()
        swagger_json = swagger_response.json()
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f'공공데이터 스펙 조회 실패: {exc}') from exc

    latest = _find_latest_dataset_info(swagger_json)
    api_url = f"{ODCLOUD_API_BASE}{latest['path']}"

    items: list[dict[str, object]] = []
    page = 1
    per_page = 500

    while True:
        params = {
            'serviceKey': settings.public_data_api_key,
            'page': page,
            'perPage': per_page,
            'returnType': 'JSON',
        }
        try:
            response = requests.get(api_url, params=params, timeout=20)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise HTTPException(status_code=502, detail=f'최신 전주시 모범식당 조회 실패: {exc}') from exc

        rows = payload.get('data', [])
        if not isinstance(rows, list):
            break

        items.extend(rows)

        current_count = int(payload.get('currentCount', len(rows)) or len(rows))
        total_count = int(payload.get('totalCount', len(items)) or len(items))
        if current_count < per_page or len(items) >= total_count:
            break
        page += 1

    normalized: list[dict[str, object]] = []
    for row in items:
        if not isinstance(row, dict):
            continue

        road_address = _safe_str(row.get(F_ROAD))
        jibun_address = _safe_str(row.get(F_JIBUN))
        merged_address = road_address or jibun_address
        food_type = _safe_str(row.get(F_FOOD_TYPE))
        main_food = _safe_str(row.get(F_MAIN_FOOD))

        normalized.append(
            {
                'name': _safe_str(row.get(F_NAME)),
                'phone': _safe_str(row.get(F_PHONE)),
                'road_address': road_address,
                'jibun_address': jibun_address,
                'address': merged_address,
                'gu': _extract_gu(merged_address),
                'dong': _extract_dong(merged_address),
                'lat': _to_float(row.get(F_LAT)),
                'lng': _to_float(row.get(F_LNG)),
                'business_status': _safe_str(row.get(F_STATUS)),
                'food_type': food_type,
                'main_menu_type': main_food,
                'last_updated': latest['dataset_date_formatted'],
                'avg_price_range': _estimate_avg_price_range(food_type, main_food),
            }
        )

    deduplicated = _deduplicate_restaurants(normalized)
    deduplicated = _correct_coordinate_outliers_with_locality(deduplicated)
    deduplicated = _apply_verified_coordinate_overrides(deduplicated)

    gu_options = sorted({item['gu'] for item in deduplicated if item['gu']})
    dong_options = sorted({item['dong'] for item in deduplicated if item['dong']})
    food_options = sorted({item['food_type'] for item in deduplicated if item['food_type']})

    return {
        'source': '공공데이터포털(odcloud)',
        'dataset': {
            'name': latest['summary'],
            'date': latest['dataset_date_formatted'],
            'path': latest['path'],
        },
        'filters': {
            'gu': gu_options,
            'dong': dong_options,
            'food_type': food_options,
        },
        'items': deduplicated,
    }



def _get_cached_latest_jeonju_restaurants() -> dict[str, object]:
    now = time.time()
    loaded_at = float(_CACHE['loaded_at'])
    payload = _CACHE['payload']
    if payload and (now - loaded_at) < CACHE_TTL_SECONDS:
        return payload  # type: ignore[return-value]

    latest_payload = _fetch_latest_jeonju_restaurants()
    _CACHE['loaded_at'] = now
    _CACHE['payload'] = latest_payload
    return latest_payload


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


@router.get('/restaurants/jeonju-best')
def get_jeonju_best_restaurants(
    gu: str | None = Query(default=None, description='예: 덕진구'),
    dong: str | None = Query(default=None, description='예: 금암동'),
    food_type: str | None = Query(default=None, description='예: 한식'),
    business_status: str | None = Query(default='영업', description='예: 영업'),
) -> dict[str, object]:
    payload = _get_cached_latest_jeonju_restaurants()
    all_items = payload['items']
    if not isinstance(all_items, list):
        raise HTTPException(status_code=502, detail='데이터 형식 오류가 발생했습니다.')

    def _matches(value: str, query: str | None) -> bool:
        query_text = _safe_str(query)
        if not query_text:
            return True
        return value.strip().lower() == query_text.lower()

    filtered = [
        item
        for item in all_items
        if isinstance(item, dict)
        and _matches(_safe_str(item.get('gu')), gu)
        and _matches(_safe_str(item.get('dong')), dong)
        and _matches(_safe_str(item.get('food_type')), food_type)
        and _matches(_safe_str(item.get('business_status')), business_status)
    ]

    return {
        'requested_at': datetime.utcnow().isoformat() + 'Z',
        'source': payload['source'],
        'dataset': payload['dataset'],
        'filters': payload['filters'],
        'count': len(filtered),
        'items': filtered,
    }
