# 冷蔵庫レシピ (Streamlit)

冷蔵庫の写真 → 食材認識 → 食材を確認・修正 → 品数・レベル・所要時間を選択 → レシピ提案。

## 起動
```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...   # Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-..."
streamlit run app.py
```
- 同じWi-Fi内のスマホから: `streamlit run app.py --server.address 0.0.0.0` として `http://<PCのIP>:8501` を開く
  (スマホのカメラ撮影はHTTPSでのみ動作。ローカルHTTPでは「写真を選択」からカメラ起動を使用)
- モデル変更: 環境変数 `FRIDGE_RECIPE_MODEL`(既定 claude-sonnet-5-5)
- 公開時は `.streamlit/secrets.toml` に `ANTHROPIC_API_KEY = "..."` を設定
