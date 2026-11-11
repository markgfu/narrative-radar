"""User-confirmed daily discussion filter, never a research sentiment index.

Native counters are compared separately with an OR rule. Missing counters stay
unknown; neither sample ordering nor a platform's search order is a heat proof.
"""
from copy import deepcopy


SOCIAL_HEAT_POLICY = {
    "schema_version": "daily-social-heat-v1",
    "rule": "any_native_count_at_least",
    "platforms": {
        "xueqiu": {"comments": 10, "likes": 20, "reposts": 10},
        "x": {"comments": 10, "likes": 100, "reposts": 20},
    },
    "basis": "user_confirmed_product_candidate_filter",
    "cross_platform_combined": False,
    "research_indicator": False,
    "platform_hot_list": False,
}


def social_heat_policy():
    return deepcopy(SOCIAL_HEAT_POLICY)


def validate_social_heat_policy(policy):
    # Equality alone accepts True as 1, so also preserve exact scalar types.
    def exact(left, right):
        if type(left) is not type(right):
            return False
        if isinstance(right, dict):
            return set(left) == set(right) and all(exact(left[k], value) for k, value in right.items())
        return left == right
    if not exact(policy, SOCIAL_HEAT_POLICY):
        raise ValueError("社交热度规则与已确认产品门槛不一致")
    return deepcopy(policy)


def assess_social_heat(platform, engagement, policy):
    policy = validate_social_heat_policy(policy)
    if platform not in policy["platforms"]:
        raise ValueError("该平台尚未确认社交热度门槛")
    thresholds = policy["platforms"][platform]
    supplied = engagement if isinstance(engagement, dict) else {}
    counts = {key: supplied.get(key) if type(supplied.get(key)) is int and supplied[key] >= 0 else None
              for key in thresholds}
    if any(value is not None and value >= thresholds[key] for key, value in counts.items()):
        status = "passed"
    elif any(value is None for value in counts.values()):
        status = "counts_missing"
    else:
        status = "below_threshold"
    return {"heat_status": status, "heat_thresholds": deepcopy(thresholds)}
