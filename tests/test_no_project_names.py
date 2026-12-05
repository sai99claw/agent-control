"""掃全 repo:不准出現上一個專案的名字,也不准出現這台機器的絕對路徑。

## 為什麼這一條要是一支測試
這個 repo 是從一個真實專案抽出來的,而抽得乾不乾淨**沒有辦法用眼睛判斷** ——
一個漏抽的專案名、一條寫死的家目錄路徑,在別人 clone 下來之前都看不出問題,而那時
它是「這份工具只在作者的機器上跑得起來」。

## 守衛自己不准寫死那幾個字
禁詞在這支檔案裡是**拆開拼的**。不然這支守衛自己就會是它抓到的第一個檔,而處置只會是
在守衛裡加一格例外 —— 加白名單只是把這次的判斷藏起來(`docs/DISPATCH-TEMPLATE.md`
§5.7)。**這條連家目錄的絕對路徑前綴也算**:任何要在這支檔案裡提到那個前綴的地方,
都得拼 `ABSOLUTE_HOME` 這個常數,不准照抄字面(#30 round 2 撞過)。

## 兩級嚴格,而不是一張要靠人維護的白名單
- **文件級** = **任何目錄下的 `.md`**(`docs/TODO.md` §0 整節就是從那個專案搬過來的
  遷移計畫,不指名就寫不出來;`README.md`、`memory/role/*.md` 這種不在 `docs/` 底下
  的 `.md` 一樣算 —— 判準是副檔名,不是目錄),再加上 **`docs/**.html`**(
  `docs/FLOW.html` 畫的是這條管線自己的請求流程,箭頭上標著「這一步是從哪個專案的
  教訓來的」也是同一種內容)與 **`tickets/*.json`**(票的紀錄,一張票的
  outline/test_plan 裡引用「上一個專案怎麼做」是在記錄事實,不是替這個 repo 寫死
  依賴)。它們只被禁一件事:**絕對路徑**——文件可以指名來源專案,但不能替換成
  「只有作者的機器跑得起來」。
- **其他所有檔**(程式、設定、測試、`docs/` 之外的 `.html`、`tickets/` 之外的
  `.json`)四個都禁。專案特有的東西走 `board/config.json` 或專案自己的
  `scripts/gate.sh`。

兩級是一條**規則**,不是一張名單 —— 名單要靠人記得更新,而它靜默失效的那天沒有人會
知道;規則是「`.md` 這個副檔名」+「`docs/` 前綴 + `.html`」+「`tickets/` 前綴 +
`.json`」三條判準的聯集,一樣不用人維護清單。
"""

import os
import re
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import ROOT  # noqa: E402

# 拆開拼:這支檔案自己不准是它抓到的第一個。
PRIOR_PROJECT = "tab" + "by"
PRIOR_PRODUCT = "our" + "pot"
MACHINE_USER = "frank" + "sai"
ABSOLUTE_HOME = "/Us" + "ers/"

EVERYWHERE = (ABSOLUTE_HOME,)
CODE_ONLY = (PRIOR_PROJECT, PRIOR_PRODUCT, MACHINE_USER)
# 文件級的判準:任何 `.md`(不分目錄)+「`docs/` 前綴 + `.html`」+
# 「`tickets/` 前綴 + `.json`」——見上面「兩級嚴格」。
DOCUMENT_SUFFIXES = (".md",)
DOCUMENT_DIR_SUFFIXES = (("docs/", ".html"),)
DOCUMENT_DIR_ONLY = ("tickets/",)
DOCUMENT_ONLY_SUFFIX = ".json"
BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf",
                   ".woff", ".woff2", ".zip", ".gz")


def is_document(path):
    """任何 `.md`、`docs/**.html`、`tickets/*.json` 才是文件級,其餘一律程式級。"""
    lower = path.lower()
    if lower.endswith(DOCUMENT_SUFFIXES):
        return True
    if any(lower.startswith(prefix) and lower.endswith(suffix)
           for prefix, suffix in DOCUMENT_DIR_SUFFIXES):
        return True
    return (lower.startswith(DOCUMENT_DIR_ONLY)
            and lower.endswith(DOCUMENT_ONLY_SUFFIX))


def repo_files(where=ROOT):
    """追蹤中的 + 沒被忽略的未追蹤檔。

    `-z` 不是效能參數,是正確性參數:不加它,非 ASCII 路徑會被逃逸印出來,而逃逸過
    的字串 `open()` 開不起來 —— **那會安靜地變成「掃不到」**。
    """
    names = []
    for args in (["ls-files", "-z"], ["ls-files", "-z", "--others", "--exclude-standard"]):
        done = subprocess.run(["git", "-C", where, *args],
                              capture_output=True, text=True, timeout=60)
        names.extend(name for name in done.stdout.split("\0") if name)
    return sorted(set(names))


def offences(path, text):
    """回傳這個檔犯了哪幾條。**用判準本身去數**,不用近似的條件。"""
    banned = EVERYWHERE if is_document(path) else EVERYWHERE + CODE_ONLY
    return [word for word in banned if word.lower() in text.lower()]


class NoProjectNames(unittest.TestCase):

    def read(self, name):
        with open(os.path.join(ROOT, name), encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def test_the_scan_sees_something_at_all(self):
        """**一個掃了零個檔的守衛是綠的。** 先釘住它真的看到了東西
        (`docs/DISPATCH-TEMPLATE.md` §5.5「沒有輸入也算跑過」)。"""
        names = repo_files()
        self.assertGreater(len(names), 20, "掃到的檔太少,八成是 git 那一問失敗了")
        for must in ("devloop/ticket_controller.py", "devloop/board.py", "CLAUDE.md"):
            self.assertIn(must, names)

    def test_no_code_or_config_names_the_project_it_came_from(self):
        """絕對路徑在 EVERYWHERE 裡,兩級都算:這一趟全掃也守「沒有檔寫死這台機器的
        絕對路徑」(#72 刪掉只掃那一個字的重複全掃)。"""
        bad = {}
        for name in repo_files():
            if name.lower().endswith(BINARY_SUFFIXES):
                continue
            try:
                text = self.read(name)
            except (OSError, UnicodeError):
                continue
            found = offences(name, text)
            if found:
                bad[name] = found
        self.assertEqual(bad, {},
                         "專案特有的東西要走 board/config.json 或專案自己的 gate.sh")

    def test_the_guard_really_catches_a_planted_one(self):
        """**沒驗紅的守衛等於沒有守衛。** 這一條把每一個禁詞各種進去一次,確認掃得到
        —— 沒有它,上面兩條在「禁詞表是空的」時也會是綠的。"""
        for word in EVERYWHERE + CODE_ONLY:
            self.assertEqual(offences("scripts/x.py", "前面 %s 後面" % word), [word])

    def test_the_level_comes_from_the_suffix_not_from_the_file_name(self):
        """同一段字,放在 `.md` 裡放行(不分目錄)、放在別的副檔名裡照抓 —— 那是一條
        **規則**,不是一張要靠人記得更新的名單。"""
        text = "從 %s 搬過來" % PRIOR_PROJECT
        self.assertEqual(offences("docs/TODO.md", text), [])
        self.assertEqual(offences("README.md", text), [],
                         "根目錄的 .md 一樣是文件級,不是只有 docs/ 底下那些")
        self.assertEqual(offences("memory/role/README.md", text), [],
                         ".md 的文件級判準看副檔名,不看是不是在 docs/ 底下")
        self.assertEqual(offences("scripts/land.sh", text), [PRIOR_PROJECT])
        # #30 acceptance #3(#72 由 test_non_docs_non_markdown_files_are_not_relaxed 併入,
        # 那一條唯一的新輸入):守衛沒被放寬到設定檔 —— `.json` 不在 tickets/ 底下照抓。
        self.assertEqual(offences("board/config.json", text), [PRIOR_PROJECT])
        # 絕對路徑兩級都抓。
        self.assertEqual(offences("docs/TODO.md", "在 %s 底下" % ABSOLUTE_HOME),
                         [ABSOLUTE_HOME])

    def test_docs_html_and_ticket_json_are_document_level(self):
        """#30:`docs/FLOW.html`(.html 文件)與票檔紀錄(`tickets/*.json`)是文件級
        —— 可以指名來源專案,但絕對路徑仍全面禁止(acceptance #2)。"""
        text = "這一步是從 %s 學到的" % PRIOR_PROJECT
        self.assertEqual(offences("docs/FLOW.html", text), [])
        self.assertEqual(offences("tickets/23.json", text), [])
        # .html 只有在 docs/ 底下才算文件級,別的目錄照舊禁。
        self.assertEqual(offences("templates/x.html", text), [PRIOR_PROJECT])
        home_text = "在 %s底下跑" % ABSOLUTE_HOME
        self.assertEqual(offences("docs/FLOW.html", home_text), [ABSOLUTE_HOME])
        self.assertEqual(offences("tickets/23.json", home_text), [ABSOLUTE_HOME])



# D-128: the project's old name and its `A` + `C_*` environment variables are gone, with no fallback.
# Spelled apart for the same reason as above. The files that may still hold them, each for a reason:
# the two records the main session writes (rulings and hand-offs quote what was said then), the
# user's own words (docs/VISION.md, D-053: only the user edits it), the one migration that moves
# the old per-user folder (core/userdir.py) with its test, and the two pages that tell an existing
# project what changed (the old -> new tables of CHANGELOG.md and docs/MIGRATING-TO-KEEPDAG.md).
OLD_NAME = re.compile("agent" + "[-_]" + "control", re.IGNORECASE)
# The prefix alone, not only prefix + capital letter: a name built as prefix + suffix counts too.
OLD_VARIABLE = re.compile(r"\b" + "A" + "C_", re.ASCII)
OLD_NAME_KEPT = frozenset(("docs/DECISIONS.md", "docs/HANDOFF.md", "docs/VISION.md",
                           "devloop/core/userdir.py", "tests_devloop/test_userdir.py",
                           "CHANGELOG.md", "docs/MIGRATING-TO-KEEPDAG.md"))


def old_name_offences(path, text):
    """Which of the two old-name patterns `text` (the file `path`) holds, by pattern."""
    if path in OLD_NAME_KEPT:
        return []
    return [pat.pattern for pat in (OLD_NAME, OLD_VARIABLE) if pat.search(text)]


class NoOldName(unittest.TestCase):

    def test_no_file_names_the_old_project_or_its_variables(self):
        bad = {}
        for name in repo_files():
            if name.lower().endswith(BINARY_SUFFIXES):
                continue
            try:
                with open(os.path.join(ROOT, name), encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except (OSError, UnicodeError):
                continue
            found = old_name_offences(name, text)
            if found:
                bad[name] = found
        self.assertEqual(bad, {}, "D-128: the old name and its variables are renamed to KeepDAG / "
                                  "keepdag / KEEPDAG_* (docs/MIGRATING-TO-KEEPDAG.md)")

    def test_the_guard_catches_each_form(self):
        old = "agent" + "-control"
        for text in (old, old.upper(), old.replace("-", "_"), "~/." + old + "/accounts",
                     "A" + "C_HOME=/x", "export A" + "C_TEST_OUT", '"A' + 'C_" + name'):
            self.assertTrue(old_name_offences("scripts/x.py", text), text)
        for text in ("KEEPDAG_HOME", "TRAC_X", "ac_home", "actl", "an agent controls it", "PAC_MAN"):
            self.assertEqual(old_name_offences("scripts/x.py", text), [], text)
        self.assertEqual(old_name_offences("docs/DECISIONS.md", old), [])


if __name__ == "__main__":
    unittest.main()
