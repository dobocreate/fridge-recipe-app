# 冷蔵庫レシピ (Streamlit)

冷蔵庫の写真 → 食材認識 → 食材を確認・修正 → 品数・レベル・所要時間を選択 → レシピ提案。

## 起動
```bash
pip install -r requirements.txt
streamlit run app.py
```
APIキーが無い場合は **デモモード** で起動します。写真の内容に関係なくサンプルの食材と献立を返すので、
「写真 → 食材確認 → 条件選択 → 献立提案」の画面の流れだけ確認できます(画面上部に表示が出ます)。

## AIを使う(キーを設定するとデモが自動で実AIに切り替わる)
| プロバイダー | 環境変数 | 備考 |
|---|---|---|
| Gemini(無料枠あり) | `GEMINI_API_KEY` | Google AI Studio で発行。モデルは `FRIDGE_RECIPE_GEMINI_MODEL`(既定 gemini-2.5-flash) |
| Claude | `ANTHROPIC_API_KEY` | モデルは `FRIDGE_RECIPE_MODEL`(既定 claude-sonnet-5-5) |

- 両方ある場合は Gemini を優先。`FRIDGE_RECIPE_PROVIDER`(`demo` / `gemini` / `anthropic`)で明示指定も可能
- PowerShell: `$env:GEMINI_API_KEY="..."`
- 無料枠は入力(写真)が改善目的に使われる場合があります。利用規約を確認してください

## スマホから
- 同じWi-Fi内のスマホから: `streamlit run app.py --server.address 0.0.0.0` として `http://<PCのIP>:8501` を開く
  (スマホのカメラ撮影はHTTPSでのみ動作。ローカルHTTPでは「写真を選択」からカメラ起動を使用)

## 公開(Streamlit Community Cloud)
`.streamlit/secrets.toml`(または Cloud の Secrets 画面)に設定:
```toml
GEMINI_API_KEY = "..."
# ANTHROPIC_API_KEY = "sk-ant-..."
# FRIDGE_RECIPE_PROVIDER = "gemini"
```
