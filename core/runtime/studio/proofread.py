"""機械校對（proofread）：存成章節之前，替繁體中文的草稿或章節檔做一遍不需要理解內容的檢查。

只讀、不改檔，結果一律是提醒，不擋任何步驟。查得到的：半形標點夾在中文裡、引號與刪節號和專案標點設定不一致、
重複的標點或虛詞、引號括號不成對、多餘的空白、常見的簡體字。查不到的：同音或形近的錯字、漏字、用詞不當、
人名前後不一致——這些要靠通讀，輸出裡會照實說明。除 StudioCoreError 外不丟出其他例外。
"""
from __future__ import annotations

from functools import wraps
import os
from pathlib import Path
import re
import stat
from typing import Any, Callable

from runtime.studio import author_sources
from runtime.studio import style_decisions as shared
from runtime.studio.studio_core import StudioCoreError, read_project_config, validate_external_project_root
from runtime.studio.task_lock import regular_project_path

MAX_BYTES = 16 * 1024 * 1024
MAX_FINDINGS = 200
SNIPPET = 12  # 每筆提醒前後各帶幾個字的上下文
_CJK = r"㐀-䶿一-鿿豈-﫿"
_CJK_PUNCT = "，。、；：？！「」『』（）《》〈〉…—"

# 只收在繁體文字裡沒有其他正當用法的常見簡體字；兩邊通用的字（里、后、云、于、干、面、松、台、余、范、党、朴、叶、
# 价、夸、丰、几、斗、谷、制、只、才、冲、凉、泪、咏、着……）一律不收，寧可漏報也不誤報。
SIMPLIFIED = frozenset(
    "们这说对时过还进发经现点开为个国学会来动产种电业东车长门问间关见觉让认识请语读谁调谈证该话词议论记许设访讲课"
    "题类应变样机权条极标树档检专严丧两临举义乌乐乔习乡书买乱争亏亚亲亿仅从仓众优传伤伦伪体佣侠侣侦侧侨俩俭债倾"
    "偿储儿兑兰兴兹养兽冈写军农冯决况冻净减凑凤凭凯击凿刘则刚创删别剂剑剧劝办务励劲劳势勋匀华协单卖卢卫厅厉压"
    "厌厕县参双叙号叹吓吗吨听启吴呜员响哑唤啸喷嘱团园围图圆圣场坏块坚坛坝垒垦垫墙壮声壳壶处备复够头夹夺奋奖妇"
    "妈娄娱婴孙宁宝实宠审宪宫宽宾寝寻导寿将尘尝层属岁岂岗岛岭峡币帅师帐帘帜带帮库庙庞废庆庐异弃张弥弯弹强归当"
    "录彻径忆态怀怜总恋恶恼悦悬惊惧惨惩惫惭惯愤愿懒戏战户扑执扩扫扬扰抚抛抢护报担拟拢拥择挂挚挠挡挣挥捞损捣换"
    "据掷掺揽搁搂搅摄摆摇撑敌数斋斩断无旧旷显晋晒晓晕暂杀杂杆杨杰构枪柜栈栏桥桨桩梦椭楼榄横樱橱欢欧歼残殴毁毕"
    "毙气氢汇汉汤沟沥沦沧泼泽洁洒浅浆浇浊测济浏浑浓涂涌涛涡涤润涨渊渔渗温湾湿溃滚满滞滤滥滨潇潜澜灭灯灵灾灿炉"
    "炼烁烂烛烟烦烧烫热焕爱爷牵牺犹狭狮独狱猎猪猫献玛环玺琼瑶画畅畴疗疟疮疯痒瘪瘫瘾癣皑皱盏盐监盖盗盘睁瞒矫矿"
    "码砖础硕确礼祷祸离秃积称窃窍窑窜窝穷竖竞笔笼筑签简箩粮纠红纤约级纪纬纯纱纲纳纵纷纸纹纺组细织终绍绑绒结绕"
    "绘给络绝统绢绣继绩绪续缓编缘缠缩缴网罗罚罢羡翘耸耻聂聋职联聪肃肠肤肿胀胁胶脉脏脑脚脱腊腻舰舱艰艺节芦苍苏"
    "苹荐荡荣药莱莲获营萧萨葱蒋蓝蔼蕴虏虑虫虽蚀蚁蛮补衬袄装观规觅视览誉计订讥讨训讯讳讶讼讽诀评诈诉诊译试诗诚"
    "诞询详误诸诺谅谊谋谎谐谢谣谦谨谱谴贝贞负贡财责贤败货质贩贪贫购贯贱贴贵贷贸费贺贼赃赏赐赔赖赚赛赞趋跃践踪"
    "躯轨轩转轮软轰轴轻载较辅辆辈辉辑输辞辩边辽达迁迈运远违连迟适选逊递逻遗邓邮邻郑酝酱释鉴针钉钓钙钝钞钟钢钥"
    "钦钩钮钱钳铁铃铅铜铝铭银铸铺链销锁锄锅锈锋锐错锡锣锤键锻镇镜闪闭闯闲闷闸闹闻阀阁阅阔队阳阴阵阶际陆陈险随"
    "隐难雾静韦韩页顶顷项顺须顽顾顿颁预领颇频颗颜额风飘飞饥饭饮饰饱饲饺饼馆馈马驰驱驳驴驶驻驼驾骂验骗骚骤鱼鲁"
    "鲜鸟鸡鸣鸥鸦鸭鸽鸿鹅鹰麦黄齐齿龙龟")
# 連寫兩次幾乎一定是打錯的虛詞（「看看」「慢慢」這類疊字不在內）
DOUBLED = ("是是", "在在", "和和", "與與", "也也", "就就", "都都", "把把", "被被", "而而", "嗎嗎", "呢呢")  # 「的的」常是「目的的」，不收
LABELS = {
    "half_width_punctuation": "半形標點夾在中文裡", "quote_style": "引號和專案的標點設定不一致", "ellipsis_style": "刪節號和專案的標點設定不一致",
    "repeated_punctuation": "標點重複", "doubled_word": "同一個虛詞連寫兩次", "unbalanced_pair": "引號或括號不成對",
    "whitespace": "多餘的空白", "simplified_character": "簡體字",
}
LIMITS_NOTE = ("這是機械檢查：同音或形近的錯字、漏字、用詞不當與人名前後不一致查不到，仍要從頭到尾讀一遍。"
               "列出的每一項都只是提醒，是否修改由作者決定；有些寫法是刻意的。")


def _fail(message: str, code: str = "PROOFREAD_INPUT_INVALID") -> StudioCoreError:
    return StudioCoreError(message, code=code)


def _contained(function: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except StudioCoreError:
            raise
        except OSError as exc:
            raise _fail(f"校對時讀檔失敗（{type(exc).__name__}）", "PROOFREAD_IO") from None
        except Exception as exc:  # noqa: BLE001  對外只給受控的錯誤
            raise _fail(f"校對處理失敗：{type(exc).__name__}", "PROOFREAD_INTERNAL") from None
    return wrapper


def check_text(text: str, punctuation: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """回傳依行號排列的提醒；不讀任何檔案。punctuation 是專案的 writingContract.punctuation（可省略）。"""
    rules = punctuation if isinstance(punctuation, dict) else {}
    corner_quotes = rules.get("dialogueQuotes") == "corner-brackets"
    six_dot = rules.get("ellipsis") == "fullwidth-six-dot"
    findings: list[dict[str, Any]] = []

    def add(kind: str, line_number: int, line: str, start: int, end: int, note: str | None = None) -> None:
        item = {"kind": kind, "label": LABELS[kind], "line": line_number, "column": start + 1,
                "text": line[max(0, start - SNIPPET):min(len(line), end + SNIPPET)].strip()}
        if note:
            item["note"] = note
        findings.append(item)

    patterns: list[tuple[str, re.Pattern[str], str | None]] = [
        # 半形 , ; : ? ! ( ) 的任一側是中文字或中文標點；小數點與英文句子不會符合
        ("half_width_punctuation", re.compile(rf"(?<=[{_CJK}{_CJK_PUNCT}])[,;:?!()]|[,;:?!()](?=[{_CJK}{_CJK_PUNCT}])"), None),
        ("half_width_punctuation", re.compile(rf"(?<=[{_CJK}])\.(?=[{_CJK}{_CJK_PUNCT}]|\s*$)"), "句號用了半形的「.」"),
        ("repeated_punctuation", re.compile(r"([，。、；：])\1+|[，、；：][。，、；：]|。[，、；：]"), None),
        ("whitespace", re.compile(rf"(?<=[{_CJK}{_CJK_PUNCT}])[ \t]+(?=[{_CJK}{_CJK_PUNCT}])"), "中文字之間有半形空白"),
        ("whitespace", re.compile(r"(?<=\S)　+(?=\S)"), "句子中間有全形空白"),
    ]
    if corner_quotes:
        patterns.append(("quote_style", re.compile(rf"[“”‘’]|\"(?=[{_CJK}])|(?<=[{_CJK}{_CJK_PUNCT}])\""), "專案設定對白用「」"))
    if six_dot:
        # 一串「…」不是剛好兩個、或用三個以上的句點代替，都算不一致
        patterns.append(("ellipsis_style", re.compile(r"\.{3,}|。{3,}|(?<!…)(?:…|…{3,})(?!…)"), "專案設定刪節號用「……」（兩個全形刪節號）"))
    doubled = re.compile("|".join(DOUBLED))
    pairs = (("「", "」"), ("『", "』"), ("（", "）"), ("《", "》"))
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        for kind, pattern, note in patterns:
            for match in pattern.finditer(line):
                add(kind, number, line, match.start(), match.end(), note)
        for match in doubled.finditer(line):
            add("doubled_word", number, line, match.start(), match.end())
        for index, char in enumerate(line):
            if char in SIMPLIFIED:
                add("simplified_character", number, line, index, index + 1, f"「{char}」")
        for opening, closing in pairs:
            if line.count(opening) != line.count(closing):
                position = max(line.find(opening), 0)
                add("unbalanced_pair", number, line, position, position + 1, f"這一段的{opening}有 {line.count(opening)} 個、{closing}有 {line.count(closing)} 個")
        if line != line.rstrip(" \t"):
            add("whitespace", number, line, len(line.rstrip(" \t")), len(line), "行尾有空白")
    findings.sort(key=lambda item: (item["line"], item["column"], item["kind"]))
    return findings


@_contained
def proofread(project: Any, *, path: Any) -> dict[str, Any]:
    """唯讀：檢查專案裡的一個草稿或章節檔，回傳提醒清單與各類筆數。"""
    if not isinstance(project, (str, os.PathLike)) or "\x00" in os.fspath(project):
        raise _fail("--project 必須是小說資料夾的路徑")
    root = validate_external_project_root(Path(project))
    config = read_project_config(root)
    if not isinstance(path, str) or not path.strip():
        raise _fail("--path 要給專案內的相對路徑，例如 .studio-work/SCENE-002/draft.md 或 chapters/第二章.md")
    relative = Path(path).as_posix()
    try:
        target = regular_project_path(root, relative)
    except StudioCoreError:
        raise _fail(f"--path 必須位於小說資料夾內，且不可經過連結：{shared._shown(relative)}", "PROOFREAD_SOURCE_INVALID") from None
    except (OSError, ValueError):
        raise _fail("--path 無法使用（太長或含不能用的字元）", "PROOFREAD_SOURCE_INVALID") from None
    if isinstance(config, dict) and "authorSources" in config:
        author_sources.require_author_sources(root, config)
        if author_sources.is_protected_path(root, config, relative) or author_sources.protected_identity(root, config, relative) is not None:
            raise _fail(f"這個檔案在作者排除的來源內，不讀取：{shared._shown(relative)}", "PROOFREAD_SOURCE_EXCLUDED")
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        raise _fail(f"找不到檔案：{shared._shown(relative)}", "PROOFREAD_SOURCE_INVALID") from None
    if not stat.S_ISREG(info.st_mode) or shared._is_link_or_reparse(info) or info.st_size > MAX_BYTES:
        raise _fail("要校對的必須是一般的文字檔（不可為連結），而且不超過 16 MB", "PROOFREAD_SOURCE_INVALID")
    with target.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise _fail("要校對的檔案必須是 UTF-8 文字檔", "PROOFREAD_SOURCE_INVALID") from None
    contract = config.get("writingContract") if isinstance(config, dict) else None
    punctuation = contract.get("punctuation") if isinstance(contract, dict) and isinstance(contract.get("punctuation"), dict) else {}
    findings = check_text(text, punctuation)
    counts: dict[str, int] = {}
    for item in findings:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    return {
        "command": "proofread", "path": relative, "lines": len(text.splitlines()), "clean": not findings,
        "total": len(findings), "counts": counts, "findings": findings[:MAX_FINDINGS],
        "findings_omitted": max(0, len(findings) - MAX_FINDINGS),
        "punctuation_checked_against": {key: punctuation.get(key) for key in ("dialogueQuotes", "ellipsis", "emDash")},
        "blocking": False, "notes": [LIMITS_NOTE, "破折號的寫法由專案決定，這裡不檢查。"],
    }
