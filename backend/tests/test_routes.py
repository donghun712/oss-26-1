import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api import routes


class RoutesTestCase(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
