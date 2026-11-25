"""研究執行的明列模型政策；目錄可見性、實際派送與獨立性仍須宿主另驗。"""

MODELS = frozenset({'gpt-6-astra', 'gpt-6.1-sol'})
EFFORTS = frozenset({'low', 'medium', 'high', 'xhigh', 'max', 'ultra'})


def valid_model_effort(model, effort, maximum):
    if not isinstance(model, str) or model not in MODELS or not isinstance(effort, str):
        return False
    if effort not in EFFORTS or effort != maximum:
        return False
    # Sol 的新授權精確要求 Ultra；不得降級、別名替換或回退成 Astra。
    return model != 'gpt-6.1-sol' or effort == 'ultra'
