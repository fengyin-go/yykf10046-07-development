# 案例归因台

本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 案例登记 | `case` | 案例 | 案例描述、收集渠道、收件日期 |
| 分类树 | `category` | 类别 | 类别名称、父级类别、判定说明 |
| 标注样本 | `annotation` | 标注样本 | 案例编号、标注类别、标注人员 |
| 模型版本 | `model` | 模型版本 | 版本号、训练日期、训练样本数 |
| 预测结果 | `prediction` | 预测结果 | 案例编号、预测类别、置信度 |
| 置信度规则 | `confidence` | 置信度规则 | 规则名称、最低阈值、适用类别 |
| 人工复核 | `review` | 人工复核 | 预测编号、复核人员、复核意见 |
| 纠错反馈 | `feedback` | 纠错反馈 | 预测编号、错误说明、正确类别 |
| 性能指标 | `metric` | 性能指标 | 指标名称、当前值、基线值 |
| 实体提取 | `entity` | 实体提取 | 案例编号、实体名称、实体类型 |
| 关键词映射 | `keyword` | 关键词映射 | 关键词、映射类别、权重系数 |
| 批量处理 | `batch` | 批量处理 | 任务名称、案例数量、开始时间 |
| 数据来源 | `source` | 数据来源 | 来源名称、来源类型、接入方式 |
| 导出报告 | `export` | 导出报告 | 报告名称、时间范围、包含类别 |
| 审计追踪 | `audit` | 审计追踪 | 操作时间、操作类型、操作人员 |
| 阈值配置 | `threshold` | 阈值配置 | 配置名称、阈值参数、生效范围 |
| 重训触发 | `retrain` | 重训触发 | 触发原因、触发时间、新增样本数 |
| 对比视图 | `comparison` | 对比视图 | 对比名称、版本A、版本B |
| 标签建议 | `tag` | 标签建议 | 案例编号、建议标签、关联案例 |
| 超时提醒 | `overdue` | 超时提醒 | 案例编号、超时时长、提醒次数 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 试放转正与推理生效交割

模型版本页在通用登记表之外新增了「试放转正」流程，前端入口为
模型版本页内嵌的流转面板、预测结果页的签收查单面板、人工复核页面板，
以及独立工作台 `/handover`（侧栏「转正交割」）。领域逻辑集中在
`backend/app/services/flow.py`，专用接口前缀 `/api/flow`
（注册顺序先于通用资源路由，避免被 `/api/{module}/{entry_id}` 拦截）。

状态链：

```text
模型版本：试放 ──发布负责人「试放转正」──> 转正审批中（出具交割单）
        ──审批人「确认转正」──> 转正（预测入口当前生效，新接请求使用该版）
        ──旧版在途全部闭环并「完成回收」──> 切换完成
旧版本：当前生效 ──> 旧版 ──请求回收──> 回收中（登记每笔在途单待处理原因）──> 已回收/已卸下

预测申请：已受理（冻结当时模型版本/标识/工件）
        ──执行器签收（唯一有效执行，签收号绑定模型身份）──> 等待回执
        ──结果回执（含 v1 迟到回执，按申请单+签收号归因，身份不符即隔离）──> 已有结果
        ──发起复核（校验确有受理结果，快照版本与实际类目）──> 复核中 ──确认──> 已复核
值班补领核对三态：可继续 / 等回执 / 恢复旧工件
```

交割单（`GET /api/flow/notes/{单号}`）关联两版模型涉及的全部已受理预测，
以审批生效时刻为界分桶：`在途预测` 是生效前受理、实际使用旧版的单子
（其迟到结果仍归原单），`新接预测` 是生效后受理、使用转正版本的单子。
同正文多单时回执入口拒绝按正文猜测，必须带申请编号或签收号。

主要接口（请求体均接受中文业务字段与英文别名）：

| 接口 | 作用 |
| --- | --- |
| `POST /api/flow/versions` | 登记模型版本（可指定 `流转状态`/`版本角色`/`工件标识`） |
| `POST /api/flow/versions/{ref}/promote` | 发布负责人试放转正，返回推理生效交割单 |
| `POST /api/flow/notes/{no}/approve` | 审批人确认 v2 转正 |
| `POST /api/flow/versions/{ref}/recycle` | 请求回收旧版，生成回收单并写在途单 `待处理原因` |
| `POST /api/flow/recycles/{no}/complete` | 在途闭环后完成卸下，交割单转「切换完成」 |
| `POST /api/flow/orders` | 预测入口受理申请（不指定模型时路由当前生效版并冻结身份） |
| `GET /api/flow/orders/{ref}` | 查单：原签收模型身份、实际回执、补领核对结论 |
| `POST /api/flow/orders/{ref}/signoff` | 断线恢复交回旧执行器签收（同签收号幂等） |
| `POST /api/flow/orders/{ref}/claim` | 执行器领取签收 |
| `POST /api/flow/orders/{ref}/result` | 结果回执/迟到回执（模型身份核对，防覆盖） |
| `POST /api/flow/callbacks/result` | 通用回执入口（申请号/签收号/案例/正文定位） |
| `POST /api/flow/orders/{ref}/retry` | 工作台重试原申请（幂等，有效执行恒为 1） |
| `POST /api/flow/orders/{ref}/reclaim` | 值班补领核对：可继续/等回执/恢复旧工件 |
| `POST /api/flow/orders/{ref}/restore` | 按原签收恢复旧工件与归因 |
| `POST /api/flow/reviews` / `POST /api/flow/reviews/{ref}/confirm` | 发起/确认复核（无真实结果拒绝） |

同一批动作也通过通用资源契约暴露：`POST /api/model/{id}/actions`
支持 `试放转正`、`审批确认`、`请求回收`、`完成回收`；
`POST /api/prediction/{id}/actions` 支持 `签收`、`交回签收`、`收件确认`、
`结果回执`、`重试原申请`、`补领核对`、`恢复旧工件`；
`POST /api/review/{id}/actions` 的 `确认复核` 对流程复核单执行同一闸门。
业务拒绝沿用 `{ ok: false, message }`（HTTP 200）约定。

仓库外的验收剧本可参照 `verify_scenario` 的步骤：v1 延迟收件 → v2 转正审批
夹在两笔预测之间 → 新案核为 v2 → 回收 v1 查待处理原因 → 交回签收并幂等重试 →
v1 迟到回执落原单 → 两份结果分别复核版本与类目 → 同正文不得用 v2 覆盖 v1 已领件。
