# 考古发掘资料管理系统

考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。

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

## 修复移交风险判定（ARTI-0971 / MOVE-97 / FX-0971）

保存环境原先只按库房汇总，无法回答“一件彩陶跨库后是否受潮”。新增的三条链路把
**实物 → 跨库交班 → 时段读数 → 风险单 → 修复接收/闸门** 串起来：

- `env_exposure`：带起止时间的库房温湿度区间读数（传感器自动 / 补报 / 人工补录），
  是暴露引擎的数据源；迟到补报只追加新行，不改写原读数。
- `repair_handover`：跨库移交单。种子场景 `MOVE-97` 记录彩陶 `ARTI-0971` 于
  `2026-12-03 14:00` 由 `A库` 调出、交修复室的申请已受理（14:00 签名事实冻结）。
  动作：`领取申请`（修复室认领任务，**不转移保管责任**）、`确认接收`（凭风险单签收，
  保管责任转移到修复室接收修复师；超阈时为“受限接收”）、`退回申请`。
- `handover_risk`：修复移交风险单 `FX-0971`，关联实物 `ARTI-0971` 与交班单
  `MOVE-97`。风险结论以 `结论版本` 追加留存：v1 是 14:00 移交当时的冻结初判
  （safe，高湿并集 0 分钟）；传感器 14:22 补报的 A库 `13:30–14:00 / 88%RH`
  高湿段在重新判定后生成 v2（breach，并集 30 分钟 > 彩陶阈值 20 分钟）。

判定引擎 `backend/app/services/exposure.py` 的四条硬规则：

1. **保管截止线**：读数按“实物 × 保管段 × 库位”归因；A库 14:00 之后的读数
   （如补录的 `14:10–14:40 / 92%RH`）一律排除，不得累计给已调走的 ARTI-0971；
   跨截止点的区间裁剪到 14:00。
2. **重合去重**：同一时段的重合/相邻区间按并集计一段暴露时长。补录的
   `13:40–13:55` 完全包含在 `13:30–14:00` 内，并集仍为 30 分钟（不是 45 分钟）。
3. **材质阈值**：`MATERIAL_POLICIES` 按材质匹配，彩陶/彩绘陶为
   `RH≥75%` 计高湿、高湿并集时长上限 20 分钟、峰值 ≥95%RH 临界；普通陶、
   瓷器、青铜、木器等各有阈值。
4. **责任与闸门**：超阈时查询返回触发段与复查责任库位（触发段所在的 `A库`
   及库位责任人 `保管员M`）。风险单未闭环前，修复档案的 `实施不可逆处理`
   （及 `完成修复`）被 `RestorationRecordService` 闸门拦截，返回信息点名风险单
   与复查库位；A库 `登记复查` + 修复方 `闭环放行` 后才解除。复查与闭环只追加
   办理记录，不改写读数和历史结论版本。

专用接口（通用 `/api/{module}` 列表/登记/动作之外）：

```text
GET  /api/risk-sheet/{id}                      风险单详情 + 实时评估 + 闸门 + 保管视图
GET  /api/risk-sheet/by-move/MOVE-97           按交班单查风险包
GET  /api/risk-sheet/by-artifact/ARTI-0971     按实物查风险单
POST /api/risk-sheet/{id}/reassess             纳入全部读数重新判定，追加结论版本
POST /api/risk-sheet/{id}/recheck              A库登记复查结论
POST /api/risk-sheet/{id}/close                修复方闭环放行（解除不可逆闸门）
GET  /api/handovers/by-code/MOVE-97            交班单 + 风险包 + 接收前后保管责任
POST /api/handover/{move_id}/claim             修复室领取申请
POST /api/handover/{move_id}/receive           修复接收接口（关联风险单/实物/交班，返回受限清单与 custody）
GET  /api/artifact-exposure/ARTI-0971?move_code=MOVE-97   实物级暴露核对
```

前端在“暴露时段读数 / 修复跨库移交 / 移交风险单”三个工作台页内置了核查台
（`frontend/src/components/RiskDeskPanel.vue`），可查看并集段、排除读数、
新旧版本与办理记录，并直接执行领取、接收、重判、复查、闭环。

### 一键核对脚本

```bash
# 引擎纯内存断言（截止线/去重/材质/裁剪）
cd backend && .venv/bin/python /workspace/scripts/check_engine.py

# 起服务后，按任务顺序驱动完整场景并做 59 项断言（会写入当前 WORKBENCH_DB）
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 &
python3 /workspace/scripts/walkthrough.py http://127.0.0.1:8000
```

脚本输出保存在 `scripts/walkthrough-output.txt`，包含三个核对问题的结论：
触发段为 A库 13:30–14:00；本次可凭单先接收并受限操作；接收前保管责任在 A库、
接收后转移到修复室沈砚。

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
| 遗址登记 | `site_register` | 遗址档案 | 遗址编号、遗址名称、所属年代 |
| 探方布设 | `trench_layout` | 探方档案 | 探方编号、所属遗址、边长尺寸 |
| 地层记录 | `stratum_record` | 地层档案 | 所属探方、层位编号、土层描述 |
| 遗物登记 | `artifact_register` | 遗物档案 | 遗物编号、出土地点、出土层位 |
| 遗迹记录 | `feature_record` | 遗迹档案 | 遗迹编号、所属探方、遗迹类型 |
| 摄影记录 | `photography_log` | 照片档案 | 拍摄对象、拍摄类型、拍摄角度 |
| 绘图档案 | `drawing_archive` | 绘图记录 | 绘图编号、绘图对象、绘图类型 |
| 土样采集 | `soil_sample_tag` | 土样档案 | 样品编号、取样探方、取样层位 |
| 测年鉴定 | `dating_test` | 测年记录 | 送检样品、测年方法、测年结果 |
| 文物修复 | `restoration_record` | 修复档案 | 修复对象、病害类型、修复方法 |
| 保存环境 | `conservation_env` | 环境记录 | 保存空间、温度读数、湿度读数 |
| 暴露时段读数 | `env_exposure` | 时段读数 | 读数编号、保存空间、起止时间、湿度区间 |
| 修复跨库移交 | `repair_handover` | 跨库移交单 | 移交单号、遗物编号、调出库位、调出时间 |
| 移交风险单 | `handover_risk` | 修复移交风险单 | 风险单号、关联遗物、关联移交单、结论版本、复查库位 |
| 陶器类型学 | `ceramic_typology` | 类型记录 | 器物编号、器型类型、纹饰描述 |
| 发掘日志 | `daily_journal` | 日志档案 | 发掘日期、所属探方、工作内容 |
| 测绘记录 | `survey_mapping` | 测绘数据 | 测绘对象、测绘方法、控制点数量 |
| 田野报告 | `field_report` | 报告档案 | 报告编号、所属遗址、报告章节 |
| 学术论文 | `academic_paper` | 论文档案 | 论文标题、研究遗址、作者团队 |
| 合作团队 | `cooperation_team` | 团队档案 | 团队名称、所属机构、参与人员 |
| 公众传播 | `public_outreach` | 传播资料 | 资料名称、传播主题、目标受众 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
