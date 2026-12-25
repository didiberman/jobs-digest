"""Account balances, read live from Apify and OpenRouter. Shared by the worker (alerts) and the dashboard."""
import requests

import config


def apify(token):
    """Apify's monthly usage against the account's monthly limit."""
    response = requests.get('https://api.apify.com/v2/users/me/limits', headers={'Authorization': f'Bearer {token}'}, timeout=20)
    response.raise_for_status()
    data = response.json()['data']
    used, limit = data['current']['monthlyUsageUsd'], data['limits']['maxMonthlyUsageUsd']
    return {'used': round(used, 2), 'limit': round(limit, 2), 'remaining': round(limit - used, 2),
            'resets': (data.get('monthlyUsageCycle') or {}).get('endAt', '')[:10]}


def openrouter(api_key):
    """OpenRouter credit left on the whole account, plus what this key spent today and this month.
    total_credits is everything ever bought, so it is not a limit; 'remaining' is what matters."""
    headers = config.openrouter_headers(api_key)
    response = requests.get('https://openrouter.ai/api/v1/credits', headers=headers, timeout=20)
    response.raise_for_status()
    data = response.json()['data']
    out = {'used': round(data['total_usage'], 2), 'limit': round(data['total_credits'], 2),
           'remaining': round(data['total_credits'] - data['total_usage'], 2)}
    try:  # per-key usage is a bonus; the balance above is what alerts use
        key = requests.get('https://openrouter.ai/api/v1/key', headers=headers, timeout=20)
        key.raise_for_status()
        k = key.json()['data']
        out.update(key_today=round(k.get('usage_daily') or 0, 4), key_month=round(k.get('usage_monthly') or 0, 4))
        if k.get('limit_remaining') is not None:  # a key with its own spending limit runs out before the account
            out['key_remaining'] = round(k['limit_remaining'], 2)
    except (requests.RequestException, KeyError, ValueError):
        pass
    return out
