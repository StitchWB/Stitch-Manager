"""Kiro model catalog fetching via ListAvailableModels."""

from __future__ import annotations

from typing import TypedDict, cast

import httpx


class KiroModel(TypedDict, total=False):
    modelId: str
    modelName: str
    description: str
    modelProvider: str | None
    rateMultiplier: float
    rateUnit: str
    status: str | None
    supportedInputTypes: list[str]
    tokenLimits: dict[str, int | None]
    promptCaching: dict[str, bool | int | None] | None
    additionalModelRequestFieldsSchema: dict[str, object] | None
    availableOrigins: list[str] | None


class ProxyAccount(TypedDict, total=False):
    """Minimal shape for Kiro proxy account — matches reference ProxyAccount."""

    id: str
    accessToken: str
    region: str
    provider: str
    authMethod: str
    profileArn: str | None
    machineId: str | None


def _get_q_service_endpoint(region: str | None) -> str:
    if region and region.startswith("eu-"):
        return "https://q.eu-central-1.amazonaws.com"
    return "https://q.us-east-1.amazonaws.com"


def _make_headers(account: ProxyAccount) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {account['accessToken']}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "aws-sdk-js/1.0.34 ua/2.1 os/win32#10.0.19043 lang/js md/nodejs#22.22.0 api/codewhispererstreaming#1.0.34 m/E KiroIDE-0.12.155",
        "x-amz-user-agent": "aws-sdk-js/1.0.34 KiroIDE 0.12.155",
        "x-amzn-codewhisperer-optout": "true",
    }


async def fetch_kiro_models(
    account: ProxyAccount,
    client: httpx.AsyncClient | None = None,
) -> list[KiroModel]:
    """Fetch available Kiro models via ListAvailableModels (paginated)."""
    base_url = _get_q_service_endpoint(account.get("region"))
    headers = _make_headers(account)

    all_models: list[KiroModel] = []
    next_token: str | None = None
    if client is None:
        from stitch_backend.domains.kiro_proxy.server import _get_outbound_proxy
        proxy_url = _get_outbound_proxy()
        resolved_client = httpx.AsyncClient(proxy=proxy_url)
    else:
        resolved_client = client

    async def _do_request() -> list[KiroModel]:
        nonlocal next_token
        try:
            while True:
                params: dict[str, str] = {"origin": "AI_EDITOR", "maxResults": "50"}
                if account.get("profileArn"):
                    params["profileArn"] = cast("str", account["profileArn"])
                if next_token:
                    params["nextToken"] = next_token

                url = f"{base_url}/ListAvailableModels"
                resp = await resolved_client.get(url, params=params, headers=headers)
                if resp.status_code != 200:
                    break
                data = resp.json()
                all_models.extend(data.get("models") or [])
                next_token = data.get("nextToken")
                if not next_token:
                    break
            return all_models
        finally:
            if client is None:
                await resolved_client.aclose()

    return await _do_request()
