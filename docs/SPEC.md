# 船坞船体涂层跨语采购检索接口约定

## 查询

请求使用 JSON 对象。`request_id` 在同一读者下唯一，完全相同的重试读取已签发回执。`subject` 关联同一次业务，`text` 是原始查询。`district`、`category` 可限制地区与底材，`litres` 描述请求规格。`amount` 与 `limit` 为正整数。`from_request` 关联本读者同一业务的前序回执。

`at` 是 UTC Unix 秒，可省略。目录、词典和观测取当时版本。历史请求仍需通过现在的授权和禁令。目录条目、关闭令和有效期均使用 `[opens, closes)`。

## 目录与限制

一个目录条目由 `identifier`、`title`、`detail`、`source`、`district`、`category`、`tags`、`audience`、`opens`、`closes`、`capacity`、`litres`、`quality`、`fallback`、`flags` 和 `partner` 给出。`sequence` 为来源端单调游标，`upsert` 替换条目，`withdraw` 保留游标并移出当前目录。`fallback` 的单位为 h，在没有可用观测时使用。过期配方、包装余量以及仅适用于其他底材的物料排除。

`POST /api/admin/stage` 使用 `draft, expected_generation, changes` 准备增量，`publish` 使用 `draft, effective_at` 签发，`restore` 使用 `target_generation, expected_generation, effective_at` 恢复旧内容并保留当前游标。相同编号和版本的相同操作可重试，提交到旧世代会得到 409。`restrictions` 用 `rules` 全量替换现行限制，包含 `kind, selector, subject, opens, closes, reason`。授权的 `subject` 为 `principal:role`，角色须出现在条目 `audience`。

## 检索与在线特征

主通道采用TF-IDF 余弦，只统计可见且通过准入的目录。第二候选来源为 `title_neighborhood`。系统以 `weight / (rrf_floor + rank)` 合并两个通道，原始分数不跨通道直接比较。名次和平分按标识稳定打破。

`observations` 用 `rows` 追加 `lead_hours`，包含 `identifier, field, sampled, received, schema, unit, value, origin`。`lexicon` 用 `entries` 提交 `source, target, priority, scope`。两者均带 `expected_generation` 与 `effective_at`。第 2 版使用 h，第 1 版的 min 按 `legacy_factor` 转换。采样与交付两时刻都不晚于查询时才可用，并受 `feature_ttl` 约束。按近三次有效观测的衰减权重平滑，版本兼容后再汇总。

## 签发与反馈

`coating_lots` 是最终列表，`selection` 是给船坞涂装设施采办的业务摘要。`rejected` 给出过滤原因汇总，未授权条目不参与候选统计。`binding` 记录目录、词典、限制和观测版本。上游换版后旧回执返回 `edition_changed`，客户端以新请求编号重新查询。反馈字段为 `request_id, action_id, kind, item_id, note`，同一 `action_id` 可安全重试。

## 批次认可、撤回与裁定

采办可在已签发回执上认可一个呈现批次。认可既可以走反馈通道（`kind` 为 `acknowledge`/`endorse`，`action_id` 即认可幂等键），也可以调用 `POST /api/coating/endorsement`（或 `/api/coating/endorsements`、`/api/coating/endorse`），载荷为 `request_id, endorsement_id(或 action_id), item_id(或 lot_reference/identifier), note/basis`。认可时系统从签收回执固化 `basis`（选批依据）：批次名与标识、签发名次、分配量与库存、分配原因、检索相关分与通道、到货估计与来源、业务摘要，以及配方键、证书号、证明组与证明状态，并生成中文 `basis_text`。认可记录只追加，原始依据不随后续撤回或目录变化改写。

`POST /api/coating/endorsement/withdraw`（别名 `/endorsements/withdraw`、`/withdraw`、`/revoke`；反馈通道 `kind` 为 `withdraw`/`withdraw_acknowledgement`/`revoke` 等）载荷用 `withdrawal_id`（或 `action_id`）做同一笔撤回的幂等键，并可用 `endorsement_id` 或 `(request_id, item_id)` 定位原认可。同一撤回键的并发或重复重试只生效一次（返回 `duplicate:true`）；对同一认可换键撤回也只产生一次停用效果。`GET /api/coating/endorsements?request_id=…` 回读认可台账与原始选批依据。

新询价在业务裁决前按请求时刻（`at`）裁定每条认可，回执顶层 `endorsements` 给出 `applied`、`verdicts` 与按组汇总；每个签发线的 `endorsement` 标记生效认可，`selection_basis` 给出本线选批依据。裁定码与含义：

- `active`：认可有效，该批次在排序中获得确定性优先（同组内先分配，并影响兼容族选择）。
- `withdrawn`：撤回事件已在请求时刻前到达，新询价停用该认可。
- `catalog_rolled_back`：认可锚定的目录世代早于请求时刻可见的回滚世代；目录回滚与撤回一样停用旧认可。
- `lot_absent`：认可批次不在当时目录。
- `formula_changed`：批号（`identifier`）未变但配方键不同——沿用旧批号的新配方不能继承认可。
- `proof_incomplete`：配方一致但该批次证明未补齐/仅部分补齐；同组只有部分批次补齐证明时，由系统逐条裁定，仅 `active` 认可影响签发排序。

配方身份优先取目录行的显式 `formula_hash/formula_fingerprint` 或 `formula/formula_id/recipe_id`（归一化为 `formula-hash:*`/`formula:*` 键），缺失时退回批号键 `lot:<identifier>`；证书号（`certificate_id/certificate/...`）换证不改变配方键。证明完备性由 `proof_complete/proof_status/proofs/documents/flags` 等字段归一化：显式完备才放行，显式不全或 `partial` 判 `proof_incomplete`，完全没有证明信息的旧数据不拦截。证明组取 `proof_group/formula_group/group`，缺省用目录 `partner`（`coating_family`）。

晚到的撤回只追加撤回事件，不更新 `receipts` 中的已签回执；旧回执仍按既有版本绑定校验（换版后回读得到 `edition_changed`），而认可台账中的原始 `basis` 始终可查。认可与撤回事件按 `(principal, event_key)` 唯一约束并在写事务内串行化，支持多进程/多线程并发重试。
