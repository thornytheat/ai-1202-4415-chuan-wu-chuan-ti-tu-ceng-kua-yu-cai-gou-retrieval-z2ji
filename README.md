> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 船坞船体涂层跨语采购检索

船坞涂装设施采办提交船体保养涂层询价单，服务返回兼顾涂层面积和交期的候选批号。每条建议带有效版本、检索来源和观测状态。过期配方、包装余量以及仅适用于其他底材的物料排除。

## 本地运行

```sh
export PYTHONPATH=src
python3 -m dockcoat demo
python3 -m dockcoat demo --dirty
python3 -m unittest
pytest -q
```

`demo --dirty` 使用独立的临时库，先查询登记册，再签发含错误行的增量、变更限制与观测值，最后展示变化前后的结果与拒绝原因。

## 查询与发布

```sh
python3 -m dockcoat seed
python3 -m dockcoat coating 'Hull coating' --request-id local-example
python3 -m dockcoat versions
python3 -m dockcoat serve --seed
```

`--input` 可以读取由 `working_register.json` 的 `query` 对象另存的请求。`load` 接收登记、签发、恢复、词典、限制和观测 JSON。

## Compose

```sh
docker compose up --build -d
curl -fsS http://127.0.0.1:18214/healthz
curl -fsS http://127.0.0.1:18214/routes
docker compose exec app python3 -m dockcoat demo --dirty
docker compose exec app python3 -m unittest
docker compose down
```

使用 `POST /api/coating` 提交查询，`GET /api/coating/receipt?request_id=…` 回读判断，`POST /api/coating/feedback` 记反馈。`POST /api/coating/endorsement` 在回执上认可批次并固化选批依据，`POST /api/coating/endorsement/withdraw` 幂等撤回，`GET /api/coating/endorsements` 回读依据台账；认可会影响后续检索排序，撤回、目录回滚、配方变更或证明未补齐时由系统裁定停用。变更接口需要 `SEARCH_OPERATOR_KEY`。通过 `SEARCH_READER_KEYS` 配置可读取授权条目的身份。两项均由环境注入。查询与管理的字段字典见 [接口与运行数据](docs/SPEC.md)。
