"""Common host, origin, size, error and cache policies for every blueprint."""
from flask import Flask, abort, jsonify, request
from werkzeug.exceptions import HTTPException

from src.application.errors import NeedsInput


def create_app(ui, token, blueprints):
    app = Flask(__name__, static_folder=str(ui), static_url_path="/assets")
    app.config.update(MAX_CONTENT_LENGTH=16*1024*1024, TRUSTED_HOSTS=["127.0.0.1", "localhost"])

    @app.before_request
    def origin_check():
        if request.method!="GET" and (request.headers.get("X-Workbench")!=token or
                                      request.headers.get("Origin")!=request.host_url.rstrip("/")):
            abort(403)


    @app.after_request
    def headers(response):
        response.headers.update({"X-Content-Type-Options":"nosniff","Cache-Control":"no-store",
                                 "Referrer-Policy":"no-referrer","X-Frame-Options":"SAMEORIGIN",
                                 "Content-Security-Policy":"default-src 'self'; style-src 'self'; frame-src 'self'; object-src 'none'; frame-ancestors 'self'"})
        return response


    @app.errorhandler(Exception)
    def error(e):
        if isinstance(e,HTTPException):
            return jsonify(error=e.description),e.code
        if isinstance(e,(ValueError,NeedsInput)):
            return jsonify(error=str(e)),400
        app.logger.exception("workbench error")
        return jsonify(error="操作失败，请重试或检查本机服务日志"),500


    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    for blueprint in blueprints:
        app.register_blueprint(blueprint)
    return app
