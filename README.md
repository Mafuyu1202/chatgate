# ChatGate (FastAPI版)

ローカルでも、Render / Railway みたいな PaaS でも動かしやすい形に整えた掲示板アプリ。

## ローカルでの起動

```bash
pip install -r requirements.txt
python app.py
```

- ブラウザで http://localhost:8000 を開く
- 管理者ID: `admin`
- 管理者パスワード: `1202`

## Render / Railway などにデプロイする場合

1. このフォルダを GitHub に push
2. 新しい Web Service としてリポジトリを指定
3. 起動コマンドを次のように設定

```bash
uvicorn app:app --host 0.0.0.0 --port $PORT
```

- `static/uploads` ディレクトリは自動で作成されます
- DB ファイルは `users.db`, `chat.db` がルートに作成されます（無料枠ならそのままでもOK）
