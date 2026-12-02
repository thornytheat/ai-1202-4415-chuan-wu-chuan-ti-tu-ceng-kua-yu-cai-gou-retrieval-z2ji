# 船坞船体涂层跨语采购检索的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“Hull coating”，查找当前有效叫法“船体涂层”并保留位置。 | lexicon | `src/dockcoat/coating_lexicon/contracts.py` `src/dockcoat/coating_lexicon/phrases.py` `src/dockcoat/coating_lexicon/service.py` | `tests/test_coating_lexicon.py` |
| M2 目录增量与签发 | 坞区原料接收员隔离坏行，签发或恢复船体保养涂层询价单相关名册。 | stage、publish、restore | `src/dockcoat/lot_registry/contracts.py` `src/dockcoat/lot_registry/changes.py` `src/dockcoat/lot_registry/service.py` | `tests/test_lot_registry.py` |
| M3 准入和限制 | 过期配方、包装余量以及仅适用于其他底材的物料排除。窗口与限制版本按请求时刻读取。 | restrictions | `src/dockcoat/substrate_gate/contracts.py` `src/dockcoat/substrate_gate/eligibility.py` `src/dockcoat/substrate_gate/service.py` | `tests/test_substrate_gate.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | coating | `src/dockcoat/coating_recall/contracts.py` `src/dockcoat/coating_recall/matching.py` `src/dockcoat/coating_recall/service.py` | `tests/test_coating_recall.py` |
| M5 特征兼容 | 按采样和到达双时点读取到货小时，并提供明确的目录兜底。 | observations | `src/dockcoat/delivery_forecast/contracts.py` `src/dockcoat/delivery_forecast/history.py` `src/dockcoat/delivery_forecast/service.py` | `tests/test_delivery_forecast.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排兼顾涂层面积和交期的候选批号。 | coating | `src/dockcoat/stock_bundles/contracts.py` `src/dockcoat/stock_bundles/selection.py` `src/dockcoat/stock_bundles/service.py` | `tests/test_stock_bundles.py` |
| M7 签发和回读 | 生成兼顾涂层面积和交期的候选批号的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/dockcoat/quote_manifest/contracts.py` `src/dockcoat/quote_manifest/audit.py` `src/dockcoat/quote_manifest/service.py` | `tests/test_quote_manifest.py` |
| M8 批次认可与裁定 | 采办在回执上认可批次并固化选批依据；认可影响后续排序，撤回/回滚停用，配方身份与证明完备性裁定继承。 | endorsement、withdraw、endorsements | `src/dockcoat/endorsement/contracts.py` `src/dockcoat/endorsement/service.py` `src/dockcoat/provenance.py` | `tests/test_endorsement_acceptance.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/dockcoat/coating_lexicon/service.py` | `tests/test_coating_lexicon.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/dockcoat/substrate_gate/eligibility.py` | `tests/test_substrate_gate.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/dockcoat/lot_registry/service.py` | `tests/test_lot_registry.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/dockcoat/coating_recall/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/dockcoat/delivery_forecast/history.py` | `tests/test_delivery_forecast.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/dockcoat/coating_recall/service.py` | `tests/test_coating_recall.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/dockcoat/coating_lexicon/phrases.py` | `tests/test_coating_lexicon.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/dockcoat/coating_recall/matching.py` | `tests/test_coating_recall.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/dockcoat/coating_recall/service.py` | `tests/test_coating_recall.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/dockcoat/quote_manifest/audit.py` | `tests/test_quote_manifest.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-55 | 认可低名次批次后再次询价 | 认可只落台账不影响排序，或跨请求状态污染 | 裁定有效的认可作为排序首键并随回执输出依据 | `src/dockcoat/stock_bundles/selection.py` `src/dockcoat/endorsement/service.py` | `tests/test_endorsement_acceptance.py::TestBatchEndorsement::test_endorse_records_basis_and_changes_later_ranking` |
| TRAP-56 | 同一笔撤回并发重试 | 并发插入产生多条撤回或重复停用 | `(principal,event_key)` 主键 + 写事务串行化 + 同目标去重 | `src/dockcoat/storage.py` `src/dockcoat/endorsement/service.py` | `tests/test_endorsement_acceptance.py::TestBatchEndorsement::test_withdrawal_restores_baseline_and_concurrent_retry_once` |
| TRAP-57 | 晚到撤回与已签回执 | 撤回改写历史回执或丢失原选批理由 | 只追加事件日志，回执行不可变，依据快照随认可永久可查 | `src/dockcoat/endorsement/service.py` | `tests/test_endorsement_acceptance.py::TestBatchEndorsement::test_late_withdrawal_cannot_rewrite_signed_receipt_and_basis_remains` |
| TRAP-58 | 目录回滚后旧认可仍生效 | 回滚复活旧信任或继续加权旧认可 | restore 记录回滚世代，早于回滚锚定的认可裁定为 `catalog_rolled_back` | `src/dockcoat/lot_registry/service.py` `src/dockcoat/endorsement/service.py` | `tests/test_endorsement_acceptance.py::TestBatchEndorsement::test_catalog_rollback_deactivates_endorsement_for_new_inquiries` |
| TRAP-59 | 供应商换证与旧批号新配方 | 只按批号继承认可，或换证误杀同配方批次 | 配方键显式锚定：同配方换证书保留，配方变化判 `formula_changed` | `src/dockcoat/provenance.py` | `tests/test_endorsement_acceptance.py::TestBatchEndorsement::test_renewal_same_formula_keeps_approval_but_old_lot_new_formula_does_not` |
| TRAP-60 | 同组仅部分批次补齐证明 | 整组继承或整组否决，系统不裁定 | 逐条按证明状态裁定 `proof_incomplete`，仅完备认可影响签发 | `src/dockcoat/endorsement/service.py` | `tests/test_endorsement_acceptance.py::TestBatchEndorsement::test_partial_proof_in_group_is_adjudicated_by_system` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。
