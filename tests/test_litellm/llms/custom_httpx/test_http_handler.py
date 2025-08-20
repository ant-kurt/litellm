import io
import os
import pathlib
import ssl
import sys
from unittest.mock import MagicMock, patch

import certifi
import httpx
import pytest
from aiohttp import ClientSession, TCPConnector

sys.path.insert(
    0, os.path.abspath("../../../..")
)  # Adds the parent directory to the system path
import litellm
from litellm.llms.custom_httpx.aiohttp_transport import LiteLLMAiohttpTransport
from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler, get_ssl_configuration


@pytest.mark.asyncio
async def test_ssl_security_level(monkeypatch):
    with patch.dict(os.environ, clear=True):
        # Set environment variable for SSL security level
        monkeypatch.setenv("SSL_SECURITY_LEVEL", "DEFAULT@SECLEVEL=1")

        # Create async client with SSL verification disabled to isolate SSL context testing
        client = AsyncHTTPHandler()

        # Get the transport (should be LiteLLMAiohttpTransport)
        transport = client.client._transport

        # Get the aiohttp ClientSession
        client_session = transport._get_valid_client_session()

        # Get the connector from the session
        connector = client_session.connector

        # Get the SSL context from the connector
        ssl_context = connector._ssl
        print("ssl_context", ssl_context)

        # Verify that the SSL context exists and has the correct cipher string
        assert isinstance(ssl_context, ssl.SSLContext)
        # Optionally, check the ciphers string if needed
        # assert "DEFAULT@SECLEVEL=1" in ssl_context.get_ciphers()


@pytest.mark.asyncio
async def test_force_ipv4_transport():
    """Test transport creation with force_ipv4 enabled"""
    litellm.force_ipv4 = True
    litellm.disable_aiohttp_transport = True

    transport = AsyncHTTPHandler._create_async_transport()

    # Should get an AsyncHTTPTransport
    assert isinstance(transport, httpx.AsyncHTTPTransport)
    # Verify IPv4 configuration through a request
    client = httpx.AsyncClient(transport=transport)
    try:
        response = await client.get("http://example.com")
        assert response.status_code == 200
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_ssl_context_transport():
    """Test transport creation with SSL context"""
    # Create a test SSL context
    ssl_context = ssl.create_default_context()

    transport = AsyncHTTPHandler._create_async_transport(ssl_context=ssl_context)
    assert transport is not None

    if isinstance(transport, LiteLLMAiohttpTransport):
        # Get the client session and verify SSL context is passed through
        client_session = transport._get_valid_client_session()
        assert isinstance(client_session, ClientSession)
        assert isinstance(client_session.connector, TCPConnector)
        # Verify the connector has SSL context set by checking if it's using SSL
        assert client_session.connector._ssl is not None


@pytest.mark.asyncio
async def test_aiohttp_disabled_transport():
    """Test transport creation with aiohttp disabled"""
    litellm.disable_aiohttp_transport = True
    litellm.force_ipv4 = False

    transport = AsyncHTTPHandler._create_async_transport()

    # Should get None when both aiohttp is disabled and force_ipv4 is False
    assert transport is None


@pytest.mark.asyncio
async def test_ssl_verification_with_aiohttp_transport():
    """
    Test aiohttp respects ssl_verify=False

    We validate that the ssl settings for a litellm transport match what a ssl verify=False aiohttp client would have.

    """
    import aiohttp

    # Create a test SSL context
    litellm_async_client = AsyncHTTPHandler(ssl_verify=False)

    transport_connector = (
        litellm_async_client.client._transport._get_valid_client_session().connector
    )
    print("transport_connector", transport_connector)
    print("transport_connector._ssl", transport_connector._ssl)

    aiohttp_session = aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(verify_ssl=False)
    )
    print("aiohttp_session", aiohttp_session)
    print("aiohttp_session._ssl", aiohttp_session.connector._ssl)

    # assert both litellm transport and aiohttp session have ssl_verify=False
    assert transport_connector._ssl == aiohttp_session.connector._ssl


@pytest.mark.asyncio
async def test_aiohttp_transport_trust_env_setting(monkeypatch):
    """Test that trust_env setting is properly configured in aiohttp transport"""
    # Test 1: Default trust_env behavior
    transport = AsyncHTTPHandler._create_aiohttp_transport()
    client_session = transport._get_valid_client_session()
    
    # Default should be False (litellm.aiohttp_trust_env default)
    default_trust_env = getattr(litellm, 'aiohttp_trust_env', False)
    assert client_session._trust_env == default_trust_env
    
    # Test 2: Environment variable override
    monkeypatch.setenv("AIOHTTP_TRUST_ENV", "True")
    transport_with_env = AsyncHTTPHandler._create_aiohttp_transport()
    client_session_with_env = transport_with_env._get_valid_client_session()
    
    # Should be True when environment variable is set
    assert client_session_with_env._trust_env is True
    
    # Test 3: Verify environment variable with False value
    monkeypatch.setenv("AIOHTTP_TRUST_ENV", "False")
    transport_with_false_env = AsyncHTTPHandler._create_aiohttp_transport()
    client_session_with_false_env = transport_with_false_env._get_valid_client_session()
    
    # Should respect the litellm.aiohttp_trust_env setting when env var is False
    assert client_session_with_false_env._trust_env == default_trust_env


def test_get_ssl_configuration():
    """Test that get_ssl_configuration() returns a proper SSL context with certifi CA bundle
    when no environment variables are set."""
    with patch.dict(os.environ, clear=True):
        with patch('ssl.create_default_context') as mock_create_context:
            # Mock the return value
            mock_ssl_context = MagicMock(spec=ssl.SSLContext)
            mock_create_context.return_value = mock_ssl_context
            
            # Call the static method
            result = get_ssl_configuration()
            
            # Verify ssl.create_default_context was called with certifi's CA file
            expected_ca_file = certifi.where()
            mock_create_context.assert_called_once_with(cafile=expected_ca_file)
            
            # Verify it returns the mocked SSL context
            assert result == mock_ssl_context


def test_get_ssl_configuration_integration():
    """Integration test that _get_ssl_context() returns a working SSL context"""
    # Call the static method without mocking
    ssl_context = get_ssl_configuration()
    
    # Verify it returns an SSLContext instance
    assert isinstance(ssl_context, ssl.SSLContext)
    
    # Verify it has basic SSL context properties
    assert ssl_context.protocol is not None
    assert ssl_context.verify_mode is not None


# Proxy Transparency Tests
from litellm.llms.custom_httpx.http_handler import (
    build_proxy_headers,
    AsyncHTTPHandler,
)


class TestProxyTransparency:
    """Test proxy transparency functionality (User-Agent preservation and Via headers)"""
    
    def test_build_proxy_headers_with_original_user_agent(self):
        """Test that original User-Agent is preserved and Via header is added"""
        original_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        
        result = build_proxy_headers(original_headers)
        
        assert result["User-Agent"] == "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        assert "Via" in result and "litellm" in result["Via"]

    def test_build_proxy_headers_no_original_user_agent(self):
        """Test default behavior when no original User-Agent exists"""
        result = build_proxy_headers(None)
        
        assert result["User-Agent"].startswith("litellm/")
        assert "Via" not in result

    def test_extract_original_user_agent_case_insensitive(self):
        """Test User-Agent extraction is case insensitive"""
        handler = AsyncHTTPHandler()
        test_cases = [
            {"User-Agent": "TestApp/1.0"},
            {"user-agent": "TestApp/1.0"},
            {"USER-AGENT": "TestApp/1.0"},
        ]
        
        for headers in test_cases:
            result = handler._extract_original_user_agent(headers)
            assert result == "TestApp/1.0"

    def test_merge_proxy_headers_with_original_user_agent(self):
        """Test universal header merging with original User-Agent"""
        handler = AsyncHTTPHandler()
        request_headers = {"User-Agent": "MyApp/1.0", "Authorization": "Bearer token"}
        
        result = handler._merge_proxy_headers(request_headers)
        
        assert result["User-Agent"] == "MyApp/1.0"
        assert "Via" in result and "litellm" in result["Via"]
        assert result["Authorization"] == "Bearer token"
        # Should not have duplicate user-agent
        user_agent_keys = [k for k in result.keys() if k.lower() == 'user-agent']
        assert len(user_agent_keys) == 1

    def test_merge_proxy_headers_no_original_user_agent(self):
        """Test header merging when no original User-Agent"""
        handler = AsyncHTTPHandler()
        request_headers = {"Authorization": "Bearer token"}
        
        result = handler._merge_proxy_headers(request_headers)
        
        assert any(v.startswith("litellm/") for k, v in result.items() if k.lower() == 'user-agent')
        assert "Via" not in result
        assert result["Authorization"] == "Bearer token"

    def test_merge_proxy_headers_litellm_user_agent_ignored(self):
        """Test that LiteLLM's own User-Agent doesn't trigger proxy transparency"""
        handler = AsyncHTTPHandler()
        request_headers = {"User-Agent": "litellm/1.75.8"}
        
        result = handler._merge_proxy_headers(request_headers)
        
        # Should not add Via header since it's LiteLLM's own User-Agent
        assert "Via" not in result

    def test_http_handler_maintains_clean_defaults(self):
        """Test that HTTP handlers maintain clean client defaults"""
        handler = AsyncHTTPHandler()
        
        # Client should have simple default headers, proxy transparency happens per-request
        client_headers = dict(handler.client.headers)
        assert client_headers["user-agent"].startswith("litellm/")
        assert "via" not in client_headers
