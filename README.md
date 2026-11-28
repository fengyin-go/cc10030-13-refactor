# 航次编排协作台

航运调度员、船长和港口代理共同编排航线、分配船舶、登记货物并跟踪每个航次的装载与到港状态。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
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
| 船舶档案 | `vessel` | 船舶 | 船名、总吨位、载重吨 |
| 航线编排 | `route` | 航线 | 起运港、目的港、经停港口 |
| 航次编排 | `voyage` | 航次 | 船舶编号、航线编号、计划离港 |
| 货物登记 | `cargo` | 货物 | 货物品名、托运方、件数 |
| 船员排班 | `crew_shift` | 排班单 | 船员姓名、岗位、上船日期 |
| 燃料记录 | `fuel_log` | 燃料记录 | 船舶编号、加油港口、燃料类型 |
| 港口挂靠 | `port_call` | 挂靠记录 | 航次编号、挂靠港口、预计到港 |
| 箱号登记 | `container` | 集装箱 | 箱号、箱型尺寸、封条编号 |
| 气象预警 | `weather_alert` | 预警通知 | 预警海域、预警类型、预警等级 |
| 事故记录 | `accident_log` | 事故记录 | 发生时间、发生海域、涉事船舶 |
| 船舶检验 | `inspection` | 检验记录 | 船舶编号、检验类型、检验机构 |
| 通关申报 | `clearance` | 申报单 | 航次编号、申报类型、申报港口 |
| 租船合约 | `charter` | 合约单 | 租用船舶、承租方、日租金 |
| 泊位安排 | `berth` | 泊位安排 | 港口名称、泊位编号、靠泊船舶 |
| 舱单编制 | `manifest` | 舱单 | 航次编号、货物清单、托运方汇总 |
| 航海日志 | `voyage_log` | 日志条目 | 航次编号、记录时刻、船位经纬度 |
| 船舶保养 | `maintenance` | 保养记录 | 船舶编号、保养项目、保养周期 |
| 船员证书 | `crew_cert` | 证书记录 | 船员姓名、证书类型、证书编号 |
| 调度指令 | `dispatch_note` | 指令单 | 接收船舶、指令内容、发出时间 |
| 费率核算 | `tariff` | 费率单 | 服务项目、计费单位、标准费率 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，用于承载真实业务差异并维持36题位容量。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

### 登记办理边界

航次编排和通关申报的登记表引用核验收拢在 `backend/app/services/registration.py`：

- 各模块只声明引用探针（船舶、航线、租船合约、航次）和落库动作，引用核验、
  失败回执与受理回执由边界统一签发；
- 登记接口仍返回原有的 `{ ok, message, entry }` 回执结构，成功或拒绝的文案格式
  不变；受理回执与本次实际核验到的引用通过 `GET /api/{module}/{id}/receipt` 查询；
- 办理请求号（`request_id`）用于幂等：响应丢失后重试会拿回已经受理的同一条记录；
- 航次登记回执固化船舶/航线归属快照，通关申报消费航次时核对该归属，
  航线后续停用不会让已受理申报的航次归属漂移。

通关申报的补件、审核、撤回和港口挂靠放行见
`backend/app/services/clearance_workflow.py` 与 `frontend/src/domain/clearance.ts`：

- 补件始终挂在原受理号下，重复提交同一办理请求号不会重复补件；
- 审核提交先受理，审核结果可暂留（送达前不生效）；
- 审核暂留或错件撤回期间，港口挂靠申报离港只能留下“待执行”的放行申请，
  不能完成正式放行；每次申请都记录“此前是否已受理”和原放行申请号；
- 撤回会给出结论：错件曾随首轮审理生效后被撤回，或错件在审核生效前已经撤下。

前端在通关申报列表点“办理”查看原受理号、航次归属核对、补件、放行申请和办理日志。

领域：应用开发
子方向：web前端/全栈开发
