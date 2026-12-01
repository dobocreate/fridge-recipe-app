"""冷蔵庫レシピアプリ: 画像処理・Claude API呼び出し・Markdown出力"""
from __future__ import annotations

import base64
import io
import os
from datetime import datetime

from PIL import Image, ImageOps

MODEL = os.environ.get("FRIDGE_RECIPE_MODEL", "claude-sonnet-5-5")
MAX_IMAGE_SIDE = 1568  # px。これ以上は縮小して通信量とAPIコストを抑える
MAX_IMAGES = 6

LEVELS = {
    "初心者": (
        "料理初心者向け。工程は少なく(5工程以内を目安)、切り方・火加減・加熱時間・"
        "調味料の分量(大さじ/小さじ)を具体的に書く。電子レンジやフライパン1つで作れる料理を優先。"
        "特殊な調味料や技術は避ける。"
    ),
    "主婦レベル": (
        "日常的に料理をする人向け。常備調味料を活用し、複数品を並行して作る段取りを前提にする。"
        "工程の説明は簡潔でよい。作り置きや食材の使い切りも意識する。"
    ),
}
TIME_OPTIONS = [15, 30, 45, 60]
DISH_COUNT_OPTIONS = [1, 2, 3, 4, 5]


# ---------- 画像 ----------
def prepare_image(data: bytes) -> tuple[str, str]:
    """画像を向き補正・縮小・JPEG化し (media_type, base64) を返す。"""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    img = img.convert("RGB")
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return "image/jpeg", base64.standard_b64encode(buf.getvalue()).decode()


# ---------- AIバックエンド(demo / gemini / anthropic) ----------
# parts: [("text", str) | ("image", media_type, base64)]  を渡し、tool のスキーマに沿った dict を返す。
GEMINI_MODEL = os.environ.get("FRIDGE_RECIPE_GEMINI_MODEL", "gemini-2.5-flash")


class AnthropicBackend:
    name = "anthropic"
    is_demo = False

    def __init__(self, api_key: str):
        import anthropic

        self._c = anthropic.Anthropic(api_key=api_key)

    def structured(self, parts, tool, max_tokens, context=None):
        content = []
        for p in parts:
            if p[0] == "text":
                content.append({"type": "text", "text": p[1]})
            else:
                content.append({"type": "image", "source": {"type": "base64", "media_type": p[1], "data": p[2]}})
        resp = self._c.messages.create(
            model=MODEL,
            max_tokens=max_tokens,
            tools=[tool],
            tool_choice={"type": "tool", "name": tool["name"]},
            messages=[{"role": "user", "content": content}],
        )
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use" and block.name == tool["name"]:
                return block.input
        raise RuntimeError("AIから想定した形式の応答が得られませんでした。もう一度お試しください。")


class GeminiBackend:
    name = "gemini"
    is_demo = False

    def __init__(self, api_key: str):
        from google import genai

        self._c = genai.Client(api_key=api_key)

    def structured(self, parts, tool, max_tokens, context=None):
        import json

        from google.genai import types

        contents = []
        for p in parts:
            if p[0] == "text":
                contents.append(p[1])
            else:
                contents.append(types.Part.from_bytes(data=base64.b64decode(p[2]), mime_type=p[1]))
        resp = self._c.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_json_schema=tool["input_schema"],
                max_output_tokens=max_tokens,
            ),
        )
        try:
            return json.loads(resp.text)
        except (TypeError, ValueError) as e:
            raise RuntimeError("AIから想定した形式の応答が得られませんでした。もう一度お試しください。") from e


class DemoBackend:
    """APIキー不要のサンプル応答。画面の流れ(写真→食材→献立)の確認用。写真の中身は見ていない。"""

    name = "demo"
    is_demo = True

    _SAMPLE_INGREDIENTS = [
        ("キャベツ", "野菜", "高"), ("にんじん", "野菜", "高"), ("玉ねぎ", "野菜", "高"),
        ("豚こま切れ肉", "肉", "高"), ("卵", "卵・乳製品", "高"), ("豆腐", "大豆製品", "中"),
        ("牛乳", "卵・乳製品", "中"), ("ご飯", "主食", "中"), ("味噌", "調味料", "高"),
        ("ケチャップ", "調味料", "低"),
    ]

    def structured(self, parts, tool, max_tokens, context=None):
        if tool["name"] == INGREDIENT_TOOL["name"]:
            return {
                "ingredients": [
                    {"name": n, "category": c, "confidence": f} for n, c, f in self._SAMPLE_INGREDIENTS
                ]
            }
        return self._recipes(context or {})

    @staticmethod
    def _recipes(ctx: dict) -> dict:
        names = ctx.get("ingredients") or ["キャベツ", "豚肉", "卵"]
        n = int(ctx.get("dish_count", 2))
        sv = int(ctx.get("servings", 2))
        limit = int(ctx.get("time_limit_min", 30))
        beginner = ctx.get("level") == "初心者"
        pick = lambda i: names[i % len(names)]  # noqa: E731
        fridge = set(names)

        def ing(name, amount):
            return {"name": name, "amount": amount, "from_fridge": name in fridge}

        a, b, c, d = pick(0), pick(1), pick(2), pick(3)
        templates = [
            {
                "name": f"{a}と{b}の塩炒め", "role": "主菜", "time_min": 15,
                "ingredients": [ing(a, "適量"), ing(b, "適量"), ing("塩", "小さじ1/2"), ing("サラダ油", "大さじ1")],
                "steps": [f"{a}と{b}を食べやすい大きさに切る", "フライパンに油を熱し、中火で2〜3分炒める",
                          "塩とこしょうで味を調える" if beginner else "塩・こしょうで調味し、強火でさっと仕上げる"],
                "tip": "火を通しすぎないのがコツです。",
            },
            {
                "name": f"{c}の味噌汁", "role": "汁物", "time_min": 10,
                "ingredients": [ing(c, "適量"), ing("味噌", "大さじ1と1/2"), ing("だしの素", "小さじ1"), ing("水", "400ml")],
                "steps": ["鍋に水とだしの素を入れて沸かす", f"{c}を切って入れ、柔らかくなるまで煮る", "火を弱めて味噌を溶き入れる"],
            },
            {
                "name": f"{d}のごま和え", "role": "副菜", "time_min": 10,
                "ingredients": [ing(d, "適量"), ing("すりごま", "大さじ1"), ing("醤油", "小さじ1")],
                "steps": [f"{d}を食べやすく切り、電子レンジ(600W)で2分加熱する", "水気を切り、すりごまと醤油で和える"],
            },
            {
                "name": "ふわとろ卵スープ", "role": "汁物", "time_min": 10,
                "ingredients": [ing("卵", "2個"), ing("鶏がらスープの素", "小さじ2"), ing("水", "400ml")],
                "steps": ["鍋に水とスープの素を入れて沸かす", "溶き卵を細く回し入れ、固まったら火を止める"],
            },
            {
                "name": "かんたん卵かけ丼", "role": "主食", "time_min": 5,
                "ingredients": [ing("ご飯", "茶碗2杯"), ing("卵", "2個"), ing("醤油", "適量")],
                "steps": ["温かいご飯に卵をのせ、醤油をかける"],
            },
        ]
        recipes = templates[:n] if n <= len(templates) else templates
        for r in recipes:
            r["servings"] = sv
        total = min(limit, max(r["time_min"] for r in recipes) + 5 * (len(recipes) - 1))
        shopping = sorted({i["name"] for r in recipes for i in r["ingredients"]
                           if not i["from_fridge"] and i["name"] not in
                           {"塩", "サラダ油", "味噌", "醤油", "水", "だしの素", "こしょう", "鶏がらスープの素", "すりごま"}})
        return {
            "menu_summary": f"【デモ表示】食材を使った{len(recipes)}品の献立(サンプル)",
            "total_time_min": total,
            "workflow": ["【デモ】実際のAI接続時は、ここに全品の効率的な段取りが入ります。"]
            + [f"{r['name']}を作る({r['time_min']}分)" for r in recipes],
            "recipes": recipes,
            "shopping_list": shopping,
        }


def get_client(provider: str | None = None, api_key: str | None = None):
    """provider: 'demo' | 'gemini' | 'anthropic' | None(キーがあれば自動判定、無ければdemo)"""
    gem = api_key if provider == "gemini" else None
    ant = api_key if provider == "anthropic" else None
    gem = gem or os.environ.get("GEMINI_API_KEY")
    ant = ant or os.environ.get("ANTHROPIC_API_KEY")
    if provider is None:
        provider = "gemini" if gem else "anthropic" if ant else "demo"
    if provider == "demo":
        return DemoBackend()
    if provider == "gemini":
        if not gem:
            raise RuntimeError("GEMINI_API_KEY が設定されていません。環境変数か .streamlit/secrets.toml に設定してください。")
        return GeminiBackend(gem)
    if provider == "anthropic":
        if not ant:
            raise RuntimeError("ANTHROPIC_API_KEY が設定されていません。環境変数か .streamlit/secrets.toml に設定してください。")
        return AnthropicBackend(ant)
    raise ValueError(f"未対応のプロバイダーです: {provider}")


INGREDIENT_TOOL = {
    "name": "report_ingredients",
    "description": "写真から識別した食材の一覧を報告する",
    "input_schema": {
        "type": "object",
        "properties": {
            "ingredients": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "食材名(日本語)"},
                        "category": {
                            "type": "string",
                            "enum": ["野菜", "肉", "魚介", "卵・乳製品", "大豆製品", "主食", "調味料", "飲料", "その他"],
                        },
                        "confidence": {
                            "type": "string",
                            "enum": ["高", "中", "低"],
                            "description": "識別の確からしさ",
                        },
                    },
                    "required": ["name", "category", "confidence"],
                },
            }
        },
        "required": ["ingredients"],
    },
}

RECIPE_TOOL = {
    "name": "propose_recipes",
    "description": "条件に合う献立とレシピを提案する",
    "input_schema": {
        "type": "object",
        "properties": {
            "menu_summary": {"type": "string", "description": "献立全体の一言説明"},
            "total_time_min": {
                "type": "integer",
                "description": "全品を並行調理した場合の合計所要時間(分)",
            },
            "workflow": {
                "type": "array",
                "items": {"type": "string"},
                "description": "全品を効率よく作るための段取り(順番に)",
            },
            "recipes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "role": {"type": "string", "description": "主菜/副菜/汁物/主食など"},
                        "time_min": {"type": "integer", "description": "この1品の所要時間(分)"},
                        "servings": {"type": "integer"},
                        "ingredients": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "amount": {"type": "string"},
                                    "from_fridge": {
                                        "type": "boolean",
                                        "description": "冷蔵庫の食材リストにあるならtrue、買い足し・常備品ならfalse",
                                    },
                                },
                                "required": ["name", "amount", "from_fridge"],
                            },
                        },
                        "steps": {"type": "array", "items": {"type": "string"}},
                        "tip": {"type": "string", "description": "コツ・ポイント(任意)"},
                    },
                    "required": ["name", "role", "time_min", "servings", "ingredients", "steps"],
                },
            },
            "shopping_list": {
                "type": "array",
                "items": {"type": "string"},
                "description": "冷蔵庫にない買い足し食材(常備調味料は除く)",
            },
        },
        "required": ["menu_summary", "total_time_min", "workflow", "recipes", "shopping_list"],
    },
}


def detect_ingredients(client, images: list[tuple[str, str]]) -> list[dict]:
    """画像群から食材を認識する。images は prepare_image の戻り値のリスト。"""
    parts = []
    for i, (media_type, b64) in enumerate(images, 1):
        parts.append(("text", f"写真{i}:"))
        parts.append(("image", media_type, b64))
    parts.append(
        (
            "text",
            (
                "これらは冷蔵庫・野菜室・冷凍庫などの写真です。料理に使える食材と主要な調味料を識別し、"
                "report_ingredients で報告してください。\n"
                "- 同じ食材は複数写真で重複させず1件にまとめる\n"
                "- 判別がつかないものは confidence を「低」にする。推測で具体名を断定しない\n"
                "- 容器の中身が見えないものは含めない"
            ),
        )
    )
    return client.structured(parts, INGREDIENT_TOOL, 2000).get("ingredients", [])


def generate_recipes(
    client,
    ingredients: list[str],
    dish_count: int,
    level: str,
    time_limit_min: int,
    servings: int,
    avoid: str = "",
) -> dict:
    prompt = (
        "次の食材を使って献立を提案し、propose_recipes で報告してください。\n\n"
        f"【冷蔵庫の食材】{', '.join(ingredients)}\n"
        f"【品数】{dish_count}品(主菜・副菜・汁物などをバランスよく。1品なら満足感のある主菜または丼・麺など)\n"
        f"【人数】{servings}人分\n"
        f"【作り手のレベル】{level}: {LEVELS[level]}\n"
        f"【所要時間】全品を並行して作った場合の合計で{time_limit_min}分以内(total_time_min は必ずこの範囲に収める)\n"
        f"【避けたい食材】{avoid or 'なし'}\n\n"
        "ルール:\n"
        "- 冷蔵庫の食材を優先して使い切りを意識する。塩・砂糖・醤油・味噌・油・酒・みりん・こしょう等の"
        "常備調味料は在庫ありとみなしてよい(from_fridge は false でよい)\n"
        "- 買い足しは最小限にする。不要なら shopping_list は空配列\n"
        "- 手順は番号なしの文で、1要素1工程\n"
        "- workflow は全品の段取り(どれから始め、何を待つ間に何をするか)を書く。1品のみの場合は短くてよい"
    )
    context = {
        "ingredients": ingredients,
        "dish_count": dish_count,
        "level": level,
        "time_limit_min": time_limit_min,
        "servings": servings,
    }
    return client.structured([("text", prompt)], RECIPE_TOOL, 6000, context)


# ---------- 出力 ----------
def recipes_to_markdown(result: dict, conditions: dict) -> str:
    lines = ["# 冷蔵庫レシピ提案", ""]
    lines.append(
        f"- 品数: {conditions['dish_count']}品 / レベル: {conditions['level']} / "
        f"所要時間: {conditions['time_limit_min']}分以内 / {conditions['servings']}人分"
    )
    lines.append(f"- 使用食材リスト: {', '.join(conditions['ingredients'])}")
    lines += ["", f"## 献立: {result['menu_summary']}", f"合計所要時間(並行調理): 約{result['total_time_min']}分", ""]
    if result.get("workflow"):
        lines.append("### 段取り")
        lines += [f"{i}. {s}" for i, s in enumerate(result["workflow"], 1)]
        lines.append("")
    for r in result["recipes"]:
        lines.append(f"## {r['name']}({r['role']} / {r['time_min']}分 / {r['servings']}人分)")
        lines.append("")
        lines.append("### 材料")
        for ing in r["ingredients"]:
            mark = "" if ing.get("from_fridge") else "(買い足し・常備品)"
            lines.append(f"- {ing['name']} {ing['amount']}{mark}")
        lines += ["", "### 作り方"]
        lines += [f"{i}. {s}" for i, s in enumerate(r["steps"], 1)]
        if r.get("tip"):
            lines += ["", f"> ポイント: {r['tip']}"]
        lines.append("")
    if result.get("shopping_list"):
        lines.append("## 買い足しリスト")
        lines += [f"- {s}" for s in result["shopping_list"]]
        lines.append("")
    return "\n".join(lines)


def default_filename(source_name: str | None, ext: str = "md") -> str:
    """取り込んだ写真のファイル名 + タイムスタンプ を初期ファイル名にする。"""
    stem = os.path.splitext(os.path.basename(source_name))[0] if source_name else "fridge_recipe"
    stem = "".join(c for c in stem if c.isalnum() or c in "-_") or "fridge_recipe"
    return f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}"
