import os

import pandas as pd
import pydeck as pdk
import requests
import streamlit as st

st.set_page_config(page_title='전주시 모범식당 찾기', layout='wide')

BACKEND_URL = os.getenv('API_BASE_URL') or os.getenv('BACKEND_URL', 'http://localhost:8000')
API_URL = f'{BACKEND_URL}/restaurants/jeonju-best'


@st.cache_data(ttl=300)
def fetch_restaurants() -> dict:
    response = requests.get(API_URL, timeout=30)
    response.raise_for_status()
    return response.json()


def color_for_type(food_type: str) -> list[int]:
    palette = {
        '한식': [25, 102, 180, 190],
        '중식': [209, 67, 67, 190],
        '일식': [74, 142, 83, 190],
        '양식': [135, 98, 189, 190],
    }
    for key, color in palette.items():
        if key in food_type:
            return color
    return [255, 140, 66, 190]


def deduplicate_restaurants_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    dedup_cols = [col for col in ['name', 'address', 'phone'] if col in df.columns]
    if not dedup_cols:
        return df

    scored = df.copy()
    scored['__quality_score'] = 0

    if 'lat' in scored.columns and 'lng' in scored.columns:
        scored['__quality_score'] += (scored['lat'].notna() & scored['lng'].notna()).astype(int) * 3
    if 'main_menu_type' in scored.columns:
        scored['__quality_score'] += scored['main_menu_type'].fillna('').str.strip().ne('').astype(int) * 2
    if 'food_type' in scored.columns:
        scored['__quality_score'] += scored['food_type'].fillna('').str.strip().ne('').astype(int)
    if 'phone' in scored.columns:
        scored['__quality_score'] += scored['phone'].fillna('').str.strip().ne('').astype(int)

    scored = (
        scored.sort_values(by='__quality_score', ascending=False)
        .drop_duplicates(subset=dedup_cols, keep='first')
        .drop(columns=['__quality_score'])
        .reset_index(drop=True)
    )
    return scored


st.markdown(
    """
<style>
.block-container {
    padding-top: 1.8rem;
    padding-bottom: 2rem;
}
.hero {
    background: linear-gradient(135deg, #0f4c81 0%, #2b6a9a 45%, #5c8f6f 100%);
    border-radius: 18px;
    padding: 20px 24px;
    color: #f4fbff;
    box-shadow: 0 14px 28px rgba(16, 43, 70, 0.2);
}
.hero h1 {
    margin: 0;
    font-size: 1.9rem;
}
.hero p {
    margin: 8px 0 0 0;
    color: #dcedfb;
}
.metric-card {
    background: #ffffff;
    border: 1px solid #e3edf5;
    border-radius: 12px;
    padding: 12px 14px;
    color: #111111;
}
.metric-card b {
    color: #111111;
}
</style>
""",
    unsafe_allow_html=True,
)

st.markdown(
    """
<div class="hero">
  <h1>전주시 모범식당 찾기</h1>
  <p>공공데이터 최신 기준으로 구, 동, 음식종류를 검색하고 지도에서 바로 위치를 확인할 수 있습니다.</p>
</div>
""",
    unsafe_allow_html=True,
)

try:
    payload = fetch_restaurants()
except requests.RequestException as exc:
    st.error(f'백엔드 API 호출에 실패했습니다: {exc}')
    st.stop()

items = payload.get('items', [])
df = pd.DataFrame(items)
df = deduplicate_restaurants_df(df)
if df.empty:
    st.warning('표시할 식당 데이터가 없습니다.')
    st.stop()

filters = payload.get('filters', {})
gu_options = ['전체'] + list(filters.get('gu', []))
food_options = ['전체'] + list(filters.get('food_type', []))

st.markdown('### 검색')
col1, col2, col3 = st.columns(3)
selected_gu = col1.selectbox('구', gu_options, index=0)

if selected_gu == '전체':
    available_dong = sorted([value for value in df['dong'].dropna().unique().tolist() if str(value).strip()])
else:
    gu_filtered_for_dong = df[df['gu'] == selected_gu]
    available_dong = sorted([value for value in gu_filtered_for_dong['dong'].dropna().unique().tolist() if str(value).strip()])

dong_options = ['전체'] + available_dong
selected_dong = col2.selectbox('동', dong_options, index=0)
selected_food = col3.selectbox('음식종류', food_options, index=0)

filtered_df = df.copy()
if selected_gu != '전체':
    filtered_df = filtered_df[filtered_df['gu'] == selected_gu]
if selected_dong != '전체':
    filtered_df = filtered_df[filtered_df['dong'] == selected_dong]
if selected_food != '전체':
    filtered_df = filtered_df[filtered_df['food_type'] == selected_food]

filtered_df = filtered_df.reset_index(drop=True)

dataset = payload.get('dataset', {})
updated_date = dataset.get('date', '-')

m1, m2, m3 = st.columns(3)
m1.markdown(f"<div class='metric-card'><b>검색 결과</b><br>{len(filtered_df)}개</div>", unsafe_allow_html=True)
m2.markdown(f"<div class='metric-card'><b>최신 데이터 갱신일</b><br>{updated_date}</div>", unsafe_allow_html=True)
m3.markdown("<div class='metric-card'><b>기준 상태</b><br>영업중 식당</div>", unsafe_allow_html=True)

st.markdown('### 지도')
map_df = filtered_df.dropna(subset=['lat', 'lng']).copy()
if map_df.empty:
    st.info('지도에 표시 가능한 좌표 정보가 없습니다.')
else:
    map_df['color'] = map_df['food_type'].fillna('').apply(color_for_type)
    center_lat = float(map_df['lat'].mean())
    center_lng = float(map_df['lng'].mean())
    label_df = (
        map_df.groupby(['gu', 'dong'], dropna=False, as_index=False)[['lat', 'lng']]
        .mean()
        .fillna('')
    )
    label_df['label'] = label_df.apply(
        lambda row: f"{str(row['gu']).strip()} {str(row['dong']).strip()}".strip()
        if str(row['gu']).strip()
        else str(row['dong']).strip(),
        axis=1,
    )
    label_df = label_df[label_df['label'] != '']

    store_layer = pdk.Layer(
        'ScatterplotLayer',
        data=map_df,
        get_position='[lng, lat]',
        get_radius=70,
        get_fill_color='color',
        get_line_color=[24, 24, 24, 180],
        line_width_min_pixels=1,
        pickable=True,
        auto_highlight=True,
    )
    label_layer = pdk.Layer(
        'TextLayer',
        data=label_df,
        get_position='[lng, lat]',
        get_text='label',
        get_size=15,
        get_color=[32, 32, 32, 200],
        get_background_color=[255, 255, 255, 170],
        get_border_color=[120, 120, 120, 180],
        background=True,
        billboard=True,
        pickable=False,
    )

    view_state = pdk.ViewState(latitude=center_lat, longitude=center_lng, zoom=12, pitch=0)

    deck = pdk.Deck(
        layers=[store_layer, label_layer],
        initial_view_state=view_state,
        map_provider='carto',
        map_style='light',
        tooltip={
            'html': '<b>{name}</b><br/>구/동: {gu} {dong}<br/>유형: {food_type} · {main_menu_type}<br/>평균 가격대: {avg_price_range}<br/>갱신일: {last_updated}<br/>주소: {address}',
            'style': {'backgroundColor': '#0f2940', 'color': 'white'},
        },
    )
    st.pydeck_chart(deck, use_container_width=True)

st.markdown('### 식당 목록')
show_columns = [
    'name',
    'gu',
    'dong',
    'food_type',
    'main_menu_type',
    'avg_price_range',
    'last_updated',
    'phone',
    'address',
]

rename_columns = {
    'name': '업소명',
    'gu': '구',
    'dong': '동',
    'food_type': '음식유형',
    'main_menu_type': '주된 음식',
    'avg_price_range': '평균 가격대',
    'last_updated': '마지막 정보 갱신일',
    'phone': '전화번호',
    'address': '주소',
}

st.dataframe(
    filtered_df[show_columns].rename(columns=rename_columns),
    use_container_width=True,
    hide_index=True,
)
