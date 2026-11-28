# P05 B 成员收尾交接（2026-11-28）

## 1. 基线与范围

- 仓库：`666ghj/MiroFish`
- 基线 HEAD：`7657031ac01184afe2cb220f5ee3545573b5e843`
- 基线分支：`main`
- 本轮保留第一批、第二批已有修改，未执行 reset、checkout、restore、clean，未覆盖历史审计或动态证据。
- 本轮只完成已批准的 S0 最小改动和独立生命周期加固；未实现 Supervisor 或任何延期架构。

## 2. 模块结论

| 模块 | 结论 | 已验证边界 |
|---|---|---|
| M1 启动前统一 preflight | 已实现 | 平台、生成标志、Profile、Config 在写状态/spawn 前校验 |
| M2 Close 失败语义 | 已实现 | 超时/失败不报成功；未确认关闭不写 COMPLETED/STOPPED |
| M3 IPC 命令保留与安全重试 | 已实现 | 超时证据保留；重复命令幂等；冲突不覆盖；响应必须有关联命令 |
| M8 脚本非零退出 | 已实现 | 缺 Profile 退出码 2；不再吞掉 `SystemExit` |
| M5 进程身份持久化 | 已实现 | 七字段落盘、旧状态兼容、Windows 创建时间/exe/命令行哈希校验 |
| M4 Stop Guard | 已实现 | 无句柄按持久化身份恢复；UNKNOWN/MISMATCH 不终止、不伪报 STOPPED |
| 独立生命周期加固 | 已实现 | Close 状态先持久化再确认；终态保护；并行 Close 隔离；前端/API 结构化错误 |

M5/M4 的结论限于当前 Mode B 的 Flask/Runner 官方直连路径，不代表 WP3 Supervisor 已完成。

## 3. 关键行为

- Runner 直接启动脚本进程；M5 持久化该进程身份，不存在额外的 launcher/worker 拆分。
- 重启后 Stop：
  - `VERIFIED`：持有 Windows 进程句柄并复核身份后终止整个进程树；`taskkill` 或根进程退出未确认时保持 UNKNOWN。
  - `EXITED`：不发送信号，进入既有 finalization barrier。
  - `UNKNOWN` / `MISMATCH`：失败关闭，不写 STOPPED。
- `STOPPED` 幂等分支也会检查持久化身份；发现仍存活的已验证进程时返回状态冲突。
- Close 已实际关闭但 `env_status.json` 写入失败时返回失败；重试只补写状态，不重复关闭环境。
- 单平台 Close 失败不会跳过另一平台；parallel 会尝试所有可用平台。
- IPC 命令/响应使用原子发布；同 ID 冲突内容不能覆盖既有证据。
- Zep 不参与 Simulation 完成判定；写入 drain 失败保持 FAILED 且可重试。
- 普通 Stop/Close 业务失败仍按 D4 返回 HTTP 200 + `success=false`；参数/冲突使用明确的 400/409。

## 4. 验证结果

| 检查 | 结果 |
|---|---|
| 全量后端 | **315 passed, 1 skipped** |
| 真实 Windows 子进程身份回环 | **PASS** |
| 真实 Windows 子进程重启后 Stop | **PASS** |
| 真实 Windows 父子进程树重启后 Stop | **PASS**：根进程和子进程均确认退出 |
| 跳过项 | `test_pid_reuse_requires_approved_boot_identity`：跨 boot/PID 重用身份协议尚未批准，BLOCKED |
| 前端 API 测试 | **9 passed** |
| 前端生产构建 | **PASS**，691 modules；仅有混合导入和大 chunk 警告 |
| Python compileall | **PASS** |
| `git diff --check` | **PASS** |
| 浏览器冒烟 | 首页与“推演记录”区域实际渲染；后端未启动时历史接口按预期连接拒绝；内置浏览器不可见，未完成截图/点击验证 |
| 真实 OASIS | **未执行**：未确认隔离数据、配置、API 费用及对其他成员无影响 |

后端 JUnit 证据：`dynamic_validation/b-member-backend-tests-final.xml`（本地证据，不随源码提交）。

上述 PASS 是自动化测试、真实本地 Windows 子进程和前端构建结果，不是真实 OASIS 全流程验收。

## 5. P05 当前交付标准

- 满足当前已批准的 S0 交付范围：M1/M2/M3/M8 + M5/M4、IPC 安全重试、终态保护、错误契约和回归证据。
- 不满足 P1 全量准入：WP3 Supervisor、WP4 全故障注入、parallel 真实 OASIS 验收仍未完成。
- 单平台 P1 按 D5 不纳入本轮验收。

## 6. 明确延期/BLOCKED

- Durable fencing / command claim。
- Close admission。
- Sweep 锁与恢复协议。
- 统一 deadline、HELD/fence 语义。
- F0 rollback、current pointer、run_id 生命周期。
- 跨 boot/PID 重用身份协议。
- Windows Native ABI 变更。
- Zep 远端幂等与 delete/lease 原子协议。
- 真实 OASIS 全流程与单平台 P1 验收。

## 7. 次日集成建议

1. 先拉取远端最新提交，再基于新 HEAD 创建自己的分支。
2. 不要复用仍在 RUNNING/STOPPING/PAUSED 的 `simulation_id`；终态运行不得原地重启。
3. Stop 返回 `STOP_PENDING` 时只查询状态，不重复启动或清理证据。
4. Close 返回 `CLOSE_TIMEOUT` / `CLOSE_UNCONFIRMED` 时按 `retry_mode` 查询或对账，不写 COMPLETED。
5. IPC 冲突保留原命令/响应文件，改用新的 `command_id` 或先完成证据对账。
6. 需要真实 OASIS 验证时，先单独确认隔离目录、Mock/真实模型配置、API 费用和并行成员影响。

## 8. 提交文件范围

仅提交后端源码、三个运行脚本、P05 测试、前端 API/两个仿真视图、前端 API 测试和本交接文档。历史 `audit-preparation/`、`dynamic_validation/` 证据保留在本地，不批量暂存。
