"""冷蔵庫の写真からレシピを提案するアプリ(Streamlit / スマホ対応)"""
import hashlib
import os

import pandas as pd
import streamlit as st

import core

st.set_page_config(page_title="冷蔵庫レシピ", page_icon="🍳", layout="centered")

# スマホで見やすいように余白とボタンを調整
st.markdown(
    """
    <style>
    .block-container {padding-top: 1.2rem; padding-left: 1rem; padding-right: 1rem;}
    .stButton > button, .stDownloadButton > button {width: 100%; min-height: 3rem; font-size: 1.05rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

ss = st.session_state
ss.setdefault("camera_photos", {})  # hash -> (name, bytes)
ss.setdefault("ingredients_df", None)
ss.setdefault("result", None)
ss.setdefault("conditions", None)
ss.setdefault("first_name", None)


def _secret(name):
    try:
        return st.secrets.get(name)
    except Exception:
        return None


@st.cache_resource
def _client(provider, gemini_key, anthropic_key):
    return core.get_client(provider, gemini_key if provider == "gemini" else anthropic_key)


def client():
    """APIキー(secrets/環境変数)があれば実AI、無ければデモ(サンプル応答)で動かす。
    FRIDGE_RECIPE_PROVIDER(demo/gemini/anthropic)で明示指定も可能。"""
    gem = _secret("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    ant = _secret("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    provider = _secret("FRIDGE_RECIPE_PROVIDER") or os.environ.get("FRIDGE_RECIPE_PROVIDER")
    provider = provider or ("gemini" if gem else "anthropic" if ant else "demo")
    return _client(provider, gem, ant)


st.title("🍳 冷蔵庫レシピ")
st.caption("冷蔵庫の中身を撮影すると、条件に合わせたレシピを提案します。")
try:
    if client().is_demo:
        st.info(
            "🧪 **デモモード**: AIは接続されていません。写真の内容に関係なくサンプルの食材・献立を表示します"
            "(画面の流れの確認用)。実際のAIを使うには `GEMINI_API_KEY` を設定してください。"
        )
except Exception as e:  # noqa: BLE001
    st.error(str(e))

# ---------------- STEP 1: 写真 ----------------
st.header("① 冷蔵庫を撮影")
uploads = st.file_uploader(
    "写真を選択(複数可: 冷蔵室・野菜室・冷凍庫など)",
    type=["jpg", "jpeg", "png", "webp"],
    accept_multiple_files=True,
)
with st.expander("📷 その場でカメラ撮影"):
    shot = st.camera_input("撮影", label_visibility="collapsed")
    if shot is not None:
        data = shot.getvalue()
        h = hashlib.md5(data).hexdigest()
        if h not in ss.camera_photos:
            ss.camera_photos[h] = (f"camera_{len(ss.camera_photos) + 1}.jpg", data)
    if ss.camera_photos:
        st.write(f"撮影済み: {len(ss.camera_photos)}枚")
        if st.button("撮影済み写真をクリア"):
            ss.camera_photos = {}
            st.rerun()

photos = [(f.name, f.getvalue()) for f in uploads] + list(ss.camera_photos.values())
if len(photos) > core.MAX_IMAGES:
    st.warning(f"写真は最大{core.MAX_IMAGES}枚までです。先頭{core.MAX_IMAGES}枚を使用します。")
    photos = photos[: core.MAX_IMAGES]
if photos:
    ss.first_name = photos[0][0]
    cols = st.columns(min(len(photos), 3))
    for i, (name, data) in enumerate(photos):
        cols[i % len(cols)].image(data, width="stretch")

if st.button("食材を認識する", type="primary", disabled=not photos):
    try:
        with st.spinner("写真から食材を認識中..."):
            imgs = [core.prepare_image(d) for _, d in photos]
            found = core.detect_ingredients(client(), imgs)
        ss.ingredients_df = pd.DataFrame(
            [
                {"使う": True, "食材": x["name"], "分類": x["category"], "確度": x["confidence"]}
                for x in found
            ]
        )
        ss.result = None
    except Exception as e:  # noqa: BLE001
        st.error(f"食材の認識に失敗しました: {e}")

# ---------------- STEP 2: 食材確認 ----------------
if ss.ingredients_df is not None:
    st.header("② 食材を確認・修正")
    st.caption("誤認識は直してください。行の追加・削除もできます。確度「低」は要確認です。")
    edited = st.data_editor(
        ss.ingredients_df,
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        column_config={
            "使う": st.column_config.CheckboxColumn("使う", default=True),
            "食材": st.column_config.TextColumn("食材", required=True),
            "分類": st.column_config.SelectboxColumn(
                "分類",
                options=["野菜", "肉", "魚介", "卵・乳製品", "大豆製品", "主食", "調味料", "飲料", "その他"],
                default="その他",
            ),
            "確度": st.column_config.SelectboxColumn("確度", options=["高", "中", "低"], default="高"),
        },
        key="ingredient_editor",
    )

    # ---------------- STEP 3: 条件 ----------------
    st.header("③ 条件を選ぶ")
    dish_count = st.select_slider("何品作る?", options=core.DISH_COUNT_OPTIONS, value=2, format_func=lambda x: f"{x}品")
    level = st.radio("作り手のレベル", list(core.LEVELS.keys()), horizontal=True)
    time_limit = st.select_slider(
        "所要時間(全品の合計・並行調理)", options=core.TIME_OPTIONS, value=30, format_func=lambda x: f"{x}分以内"
    )
    servings = st.number_input("人数", min_value=1, max_value=10, value=2, step=1)
    avoid = st.text_input("避けたい食材・アレルギー(任意)", placeholder="例: えび、パクチー")

    names = [
        str(r["食材"]).strip()
        for _, r in edited.iterrows()
        if r.get("使う") and isinstance(r.get("食材"), str) and r["食材"].strip()
    ]
    st.caption(f"使用する食材: {len(names)}品目")

    if st.button("レシピを提案してもらう", type="primary", disabled=not names):
        cond = {
            "ingredients": names,
            "dish_count": dish_count,
            "level": level,
            "time_limit_min": time_limit,
            "servings": int(servings),
        }
        try:
            with st.spinner("レシピを考え中..."):
                ss.result = core.generate_recipes(
                    client(), names, dish_count, level, time_limit, int(servings), avoid
                )
            ss.conditions = cond
        except Exception as e:  # noqa: BLE001
            st.error(f"レシピの生成に失敗しました: {e}")

# ---------------- STEP 4: 結果 ----------------
if ss.result:
    res = ss.result
    st.header("④ 提案レシピ")
    st.subheader(res["menu_summary"])
    st.metric("合計所要時間(並行調理)", f"約{res['total_time_min']}分")
    if res["total_time_min"] > ss.conditions["time_limit_min"]:
        st.warning("指定の所要時間を超えています。条件を変えて再提案してください。")

    if res.get("workflow"):
        with st.expander("⏱ 段取り", expanded=len(res["recipes"]) > 1):
            for i, s in enumerate(res["workflow"], 1):
                st.write(f"{i}. {s}")

    for r in res["recipes"]:
        with st.container(border=True):
            st.subheader(r["name"])
            st.caption(f"{r['role']} ・ {r['time_min']}分 ・ {r['servings']}人分")
            st.markdown("**材料**")
            for ing in r["ingredients"]:
                tag = "" if ing.get("from_fridge") else " 🛒"
                st.write(f"- {ing['name']} {ing['amount']}{tag}")
            st.markdown("**作り方**")
            for i, s in enumerate(r["steps"], 1):
                st.write(f"{i}. {s}")
            if r.get("tip"):
                st.info(r["tip"])

    if res.get("shopping_list"):
        st.markdown("**🛒 買い足しリスト**")
        for s in res["shopping_list"]:
            st.write(f"- {s}")
    st.caption("🛒 = 買い足し・常備品")

    md = core.recipes_to_markdown(res, ss.conditions)
    st.download_button(
        "レシピを保存(Markdown)",
        data=md.encode("utf-8"),
        file_name=core.default_filename(ss.first_name),
        mime="text/markdown",
    )
