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


# ---------- Claude API ----------
def get_client(api_key: str | None = None):
    import anthropic

    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY が設定されていません。環境変数または .streamlit/secrets.toml に設定してください。"
        )
    return anthropic.Anthropic(api_key=key)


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


def _tool_input(response, tool_name: str) -> dict:
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == tool_name:
            return block.input
    raise RuntimeError("AIから想定した形式の応答が得られませんでした。もう一度お試しください。")


def detect_ingredients(client, images: list[tuple[str, str]]) -> list[dict]:
    """画像群から食材を認識する。images は prepare_image の戻り値のリスト。"""
    content = []
    for i, (media_type, b64) in enumerate(images, 1):
        content.append({"type": "text", "text": f"写真{i}:"})
        content.append(
            {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}}
        )
    content.append(
        {
            "type": "text",
            "text": (
                "これらは冷蔵庫・野菜室・冷凍庫などの写真です。料理に使える食材と主要な調味料を識別し、"
                "report_ingredients で報告してください。\n"
                "- 同じ食材は複数写真で重複させず1件にまとめる\n"
                "- 判別がつかないものは confidence を「低」にする。推測で具体名を断定しない\n"
                "- 容器の中身が見えないものは含めない"
            ),
        }
    )
    resp = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        tools=[INGREDIENT_TOOL],
        tool_choice={"type": "tool", "name": INGREDIENT_TOOL["name"]},
        messages=[{"role": "user", "content": content}],
    )
    return _tool_input(resp, INGREDIENT_TOOL["name"]).get("ingredients", [])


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
    resp = client.messages.create(
        model=MODEL,
        max_tokens=6000,
        tools=[RECIPE_TOOL],
        tool_choice={"type": "tool", "name": RECIPE_TOOL["name"]},
        messages=[{"role": "user", "content": prompt}],
    )
    return _tool_input(resp, RECIPE_TOOL["name"])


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
