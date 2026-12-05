"""sidecar 入口：PyInstaller 用这个文件打包（uvicorn 必须静态可见才能被打进去）。"""
import uvicorn

from app.main import app

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=17877, log_level="info")
