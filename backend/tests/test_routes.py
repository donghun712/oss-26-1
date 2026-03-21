import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api import routes


class RoutesTestCase(unittest.TestCase):
    def test_find_latest_dataset_info(self) -> None:
        swagger = {
            'paths': {
                '/3079790/v1/uddi:old': {'get': {'summary': 'jeonju_20240110'}},
                '/3079790/v1/uddi:new': {'get': {'summary': 'jeonju_20260219'}},
            }
        }
        latest = routes._find_latest_dataset_info(swagger)
        self.assertEqual(latest['path'], '/3079790/v1/uddi:new')
        self.assertEqual(latest['dataset_date_formatted'], '2026-02-19')

    def test_health_check(self) -> None:
        result = routes.health_check()
        self.assertEqual(result['status'], 'ok')
        self.assertIn('public_data_api_key_configured', result)
        self.assertIn('public_data_allowed_hosts', result)

    def test_validate_public_data_url_rejects_non_https(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            routes._validate_public_data_url('http://apis.data.go.kr/example')
        self.assertEqual(ctx.exception.status_code, 400)

    def test_validate_public_data_url_rejects_disallowed_host(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            routes._validate_public_data_url('https://example.com/path')
        self.assertEqual(ctx.exception.status_code, 400)

    @patch('app.api.routes.socket.getaddrinfo', return_value=[(None, None, None, None, ('8.8.8.8', 0))])
    @patch('app.api.routes.requests.get')
    def test_public_data_ping_masks_service_key(self, mock_get: Mock, _mock_dns: Mock) -> None:
        response = Mock()
        response.status_code = 200
        response.ok = True
        response.is_redirect = False
        response.text = '{"serviceKey":"SENSITIVE-KEY","value":"ok"}'
        response.raise_for_status = Mock()
        mock_get.return_value = response

        fake_settings = SimpleNamespace(
            public_data_api_key='SENSITIVE-KEY',
            public_data_allowed_hosts=('apis.data.go.kr',),
        )
        with patch('app.api.routes.settings', fake_settings):
            result = routes.public_data_ping('https://apis.data.go.kr/sample')

        self.assertEqual(result['status_code'], 200)
        self.assertNotIn('SENSITIVE-KEY', result['response_preview'])
        self.assertIn('"serviceKey":"***"', result['response_preview'])
        mock_get.assert_called_once()

    def test_deduplicate_restaurants_keeps_best_record(self) -> None:
        rows = [
            {
                'name': 'store-a',
                'phone': '',
                'road_address': '',
                'address': 'jeonju address 1',
                'lat': None,
                'lng': None,
                'food_type': 'kor',
                'main_menu_type': '',
            },
            {
                'name': 'store-a',
                'phone': '063-111-2222',
                'road_address': 'jeonju address 1',
                'address': 'jeonju address 1',
                'lat': 35.84,
                'lng': 127.12,
                'food_type': 'kor',
                'main_menu_type': 'bbq',
            },
        ]

        deduplicated = routes._deduplicate_restaurants(rows)
        self.assertEqual(len(deduplicated), 1)
        self.assertEqual(deduplicated[0]['main_menu_type'], 'bbq')
        self.assertEqual(deduplicated[0]['phone'], '063-111-2222')

    @patch('app.api.routes._geocode_address_cached', return_value=(35.84, 127.12))
    def test_deduplicate_restaurants_prefers_near_geocoded_coordinate(self, _mock_geocode: Mock) -> None:
        rows = [
            {
                'name': 'store-b',
                'phone': '063-999-0000',
                'road_address': 'jeonju address 2',
                'address': 'jeonju address 2',
                'lat': 35.80,
                'lng': 127.09,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'store-b',
                'phone': '063-999-0000',
                'road_address': 'jeonju address 2',
                'address': 'jeonju address 2',
                'lat': 35.84,
                'lng': 127.12,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
        ]

        deduplicated = routes._deduplicate_restaurants(rows)
        self.assertEqual(len(deduplicated), 1)
        self.assertEqual(deduplicated[0]['lat'], 35.84)
        self.assertEqual(deduplicated[0]['lng'], 127.12)

    def test_deduplicate_restaurants_prefers_coordinate_consistent_with_gu_locality(self) -> None:
        rows = [
            {
                'name': 'anchor-deokjin-1',
                'phone': '063-100-0001',
                'road_address': 'addr-deokjin-1',
                'address': 'addr-deokjin-1',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8512,
                'lng': 127.1391,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'anchor-deokjin-2',
                'phone': '063-100-0002',
                'road_address': 'addr-deokjin-2',
                'address': 'addr-deokjin-2',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8479,
                'lng': 127.1338,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'anchor-deokjin-3',
                'phone': '063-100-0003',
                'road_address': 'addr-deokjin-3',
                'address': 'addr-deokjin-3',
                'gu': '덕진구',
                'dong': '우아동2가',
                'lat': 35.8445,
                'lng': 127.1484,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'anchor-wansan-1',
                'phone': '063-200-0001',
                'road_address': 'addr-wansan-1',
                'address': 'addr-wansan-1',
                'gu': '완산구',
                'dong': '서신동',
                'lat': 35.8083,
                'lng': 127.1097,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'anchor-wansan-2',
                'phone': '063-200-0002',
                'road_address': 'addr-wansan-2',
                'address': 'addr-wansan-2',
                'gu': '완산구',
                'dong': '효자동3가',
                'lat': 35.8044,
                'lng': 127.1041,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'anchor-wansan-3',
                'phone': '063-200-0003',
                'road_address': 'addr-wansan-3',
                'address': 'addr-wansan-3',
                'gu': '완산구',
                'dong': '중화산동2가',
                'lat': 35.8112,
                'lng': 127.1126,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'target-store',
                'phone': '063-300-0000',
                'road_address': 'target-road',
                'address': 'target-road',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8056,
                'lng': 127.1072,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
            {
                'name': 'target-store',
                'phone': '063-300-0000',
                'road_address': 'target-road',
                'address': 'target-road',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8496,
                'lng': 127.1375,
                'food_type': 'kor',
                'main_menu_type': 'soup',
            },
        ]

        deduplicated = routes._deduplicate_restaurants(rows)
        selected = next(item for item in deduplicated if item['name'] == 'target-store')
        self.assertEqual(selected['lat'], 35.8496)
        self.assertEqual(selected['lng'], 127.1375)

    def test_correct_coordinate_outliers_with_locality_updates_far_outlier(self) -> None:
        rows = [
            {
                'name': 'n1',
                'address': 'addr-1',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8666,
                'lng': 127.1227,
            },
            {
                'name': 'n2',
                'address': 'addr-2',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8671,
                'lng': 127.1231,
            },
            {
                'name': 'n3',
                'address': 'addr-3',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8659,
                'lng': 127.124,
            },
            {
                'name': 'n4',
                'address': 'addr-4',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8668,
                'lng': 127.1218,
            },
            {
                'name': 'n5',
                'address': 'addr-5',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8674,
                'lng': 127.1242,
            },
            {
                'name': 'outlier',
                'address': 'target-road',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8203,
                'lng': 127.1043,
            },
        ]

        corrected = routes._correct_coordinate_outliers_with_locality(rows)
        selected = next(item for item in corrected if item['name'] == 'outlier')
        self.assertNotEqual((selected['lat'], selected['lng']), (35.8203, 127.1043))
        self.assertIn(
            (selected['lat'], selected['lng']),
            {
                (35.8666, 127.1227),
                (35.8671, 127.1231),
                (35.8659, 127.124),
                (35.8668, 127.1218),
                (35.8674, 127.1242),
            },
        )

    def test_correct_coordinate_outliers_with_locality_keeps_non_outlier_row(self) -> None:
        rows = [
            {
                'name': 'n1',
                'address': 'addr-1',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8666,
                'lng': 127.1227,
            },
            {
                'name': 'n2',
                'address': 'addr-2',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8671,
                'lng': 127.1231,
            },
            {
                'name': 'n3',
                'address': 'addr-3',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8659,
                'lng': 127.124,
            },
            {
                'name': 'n4',
                'address': 'addr-4',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8668,
                'lng': 127.1218,
            },
            {
                'name': 'n5',
                'address': 'addr-5',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8674,
                'lng': 127.1242,
            },
            {
                'name': 'stable',
                'address': 'stable-road',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8667,
                'lng': 127.1235,
            },
        ]

        corrected = routes._correct_coordinate_outliers_with_locality(rows)
        selected = next(item for item in corrected if item['name'] == 'stable')
        self.assertEqual(selected['lat'], 35.8667)
        self.assertEqual(selected['lng'], 127.1235)

    def test_correct_coordinate_outliers_with_locality_reconciles_two_point_group(self) -> None:
        rows = [
            {
                'name': 'gu-anchor-1',
                'address': 'a1',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8665,
                'lng': 127.1226,
            },
            {
                'name': 'gu-anchor-2',
                'address': 'a2',
                'gu': '덕진구',
                'dong': '송천동2가',
                'lat': 35.8670,
                'lng': 127.1230,
            },
            {
                'name': 'pair-good',
                'address': 'pair-1',
                'gu': '덕진구',
                'dong': '팔복동2가',
                'lat': 35.8525,
                'lng': 127.1043,
            },
            {
                'name': 'pair-bad',
                'address': 'pair-2',
                'gu': '덕진구',
                'dong': '팔복동2가',
                'lat': 35.8160,
                'lng': 127.1100,
            },
        ]

        corrected = routes._correct_coordinate_outliers_with_locality(rows)
        selected = next(item for item in corrected if item['name'] == 'pair-bad')
        self.assertEqual(selected['lat'], 35.8525)
        self.assertEqual(selected['lng'], 127.1043)


if __name__ == '__main__':
    unittest.main()
