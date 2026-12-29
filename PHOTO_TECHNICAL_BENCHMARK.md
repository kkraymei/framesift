# FrameSift 照片技术评分基准：交付是否受损、证据能说到哪一步

**文档版：1.1.2 · 研究提案 · 2026-12-30（悉尼）**。适用于离线单帧复核及同场连拍排序，不是 ISO 认证、赛事评分器、画质排行榜或镜头实验报告。与[照片评价基准](PHOTO_EVALUATION_BENCHMARK.md)并读；[旧试行标准](PHOTO_JUDGING_STANDARD.md)已存档。文档版与程序版本无关。程序从 1.1.2 起按本基准工作，接入范围见 [§5](#integration)；量尺自文档版 1.1.0 起未变，程序里标注的基准版本仍是 1.1.0。本基准没有经过盲评，也没有在用户照片上校准。

## 1. 先固定观察对象

|必须记录|记录方式示例与原因|
|---|---|
|任务与约束|目标是新闻网页的传球关系、目录包装文字还是艺术追焦？记录观看尺寸/距离、屏幕或打印条件、输出/裁切要求、意图来源。先按最终输出观看，100%/局部放大只作诊断。在没有交付任务时谈“清晰度不足”应降置信。|
|图像来源|区分 raw_mosaic（传感器马赛克）、embedded_preview（厂家 JPEG 预览）、developed_render（注明软件/配置/白平衡/曲线/降噪/锐化/色彩配置）、delivery_file（尺寸/压缩/配置）。同一 RAW 的不同预览不是同一曝光、色准或噪声测量的替代数据 [S09]。不可由 JPEG 白块断言 RAW 不可恢复。|
|区域与用途|记录 ROI 坐标或匿名区域编号、目标/背景/亮源/阴影、有效像素/覆盖、定位依据与置信；优先取任务指定细节，不能“全图锐即主体锐”。多人/多主体按任务逐一看；不确定人脸或目标时人工，不推断身份、肤色类别或美貌。|
|可比条件|同一场景/光照/距离、相近构图或对齐后比较，固定解码和显影、裁切/重采样与目标像素；注明有无参考图/靶、输出与观看环境。跨机身或不同焦距的原生像素不可直接比原始梯度。|
|可交付 vs 可挽救|交付文件的可见损失，与从 RAW/另一显影可否修复是两件事；未验证重显影则 recovery=unknown。标为可能可挽救，仅建议人工复查，不生成或覆盖原件。|

**证据域（术语是本项目定义）**：lab = 有靶标、照明、标定、测量方法等受控条件；reference = 同内容、同几何与色彩条件的真实参考对；scene_proxy = 自然图像本身或可比邻帧的间接线索；human = 在已知观看任务的人审。自然照片的边缘能量不是 ISO SFR、平坦区残差不是 ISO 传感器噪声、雾的低对比不是摄影机动态范围、人物肤色不是色卡；证据域不可通过换标签升级。进入比较前必须满足：相同任务和重要轴、交付/观看环境与输出尺寸、可比图像域及处理版本、已定位可信 ROI、足够覆盖、需要时合法许可/参考与标定齐全；失败记录 `review_reason`（needs_intent / incompatible_source / no_roi / unsupported_domain / no_reference / insufficient_signal / display_unknown / out_of_calibration / conflict），不是低分。

## 2. 人工量尺及不评分的情况

这是 **FrameSift 的有序等级，非赛事/ISO 给的阈值**。各档只有有序关系，不是等距数值、JND 或可加量纲 [R21、S19]；不以等级均值、MSE、线性权重或跨轴总分伪装效度。0=有证据表明必要细节/功能无法交付；1=必要信息残存但严重受阻；2=部分达到，能具体指出可见损失及适用的较小用途；3=满足约定交付；4=在实现该用途基础上还有可验证增益（例如同时保住关键纹理和过渡，或为已要求的裁切留出经检查的余量），不是越锐、越亮或越饱和越好。已确认达成交付但无法证明增益就给 3。只有依据已预先声明的交付任务、观看条件及适用容差的人审，或与这些目标有经验证关联的实测，才能给最终等级；无关的实验室数据或未校准代理即使精确，也不能直接映射为 0–4。若任务不适用用 not_applicable；适用但无参考/主体不明/小预览不足用 unknown。两者不可填 0/2；**值为零是判断，未知是证据状态**。单一代理只能产生诊断提示，有归因歧义还须并列解释。

|ID｜维度|0 / 1：损失证据|2：部分满足|3 / 4：可信交付 → 有额外证据的增益|
|---|---|---|---|
|T1 TARGET_DETAIL｜目标细节与焦平面|0 必须辨认的字/眼/结构不可辨；1 只剩大轮廓|目标可认，小字/纹理在约定尺度不稳|3 指定细节可辨；4 约定裁切/第二交付尺寸也经检查仍保留细微结构，无过锐假轮廓|
|T2 MOTION_RENDER｜运动表达是否可控|0 定义动作的接触点/方向不可读；1 残影使姿态难辨|大体方向清楚，局部响应变弱|3 冻结或有意拖影均达目标；4 像主体特征与表示速度的背景线条同时清楚实现约定任务|
|T3 TONAL_DETAIL｜明暗层次与重要区域剪切|0 关键层次缺失致任务不可辨；1 大片关键成分混同|重要材质部分可见，局部层次损失|3 关键区可分；4 在实际输出中同时保住极端明暗下约定的细节或过渡，不要求全幅无剪切|
|T4 NOISE_TEXTURE｜噪声、纹理与降噪|0 假纹/噪声或涂抹毁掉必要纹理；1 只剩粗结构|部分糙点/平滑遮住细节|3 目标尺寸下噪声与保真适配；4 在已约定低照或裁切用途下仍分清真实细纹且不出现可见涂抹|
|T5 COLOR_RENDER｜颜色、白平衡与配置|0 在已知任务/可靠参考下，必要颜色区分失效；1 偏差严重妨碍识别|相对色彩偏移局部可见并影响具体对象|3 按既定参考或交付意图稳定；4 对已声明的困难色/邻帧/第二媒介也验证成功；未知色准不得据风格给 0|
|T6 RENDER_ARTIFACT｜编码、重采样与锐化伪影|0 块效应、带状/晕圈等抹掉任务信息；1 大面积可见且干扰|可见伪影局部妨碍关键区域|3 在交付条件不干扰；4 多一个已约定用途/版本也经检查保持边缘与渐变，并非放大倍率越高越好|
|T7 GEOMETRY_OPTICS｜几何、镜头像差与交付余量|0 指定几何/实际裁切尺寸已不满足用途；1 严重误差或边缘色散遮住必要信息|指定直线/边缘或裁切余量部分不满足|3 满足约定的结构/输出；4 在约定更严的复用/边缘区域也实证满足，无无谓几何拉正|

**不要双罚或双奖。** 美学与技术的全部轴均以独立观察 ID（observation_id）去重，而不是简单以轴名或疑似原因去重。为同一可见现象如 T1/T2 拖影、T3/T5 通道剪切、T1/T4/T6 过度降噪的纹理损失共享一个 ID，记一个主要机制（或 cause=undetermined），其余关系只交叉引用；另一处独立损失另建 ID。若证据不足以区分，将其交人工，不擅自加权累计。降噪后的塑料纹理不能被“低噪”和“高质量”奖励两次。没要求几何忠实的鱼眼、长曝水面、逆光剪影、舞台混光、黑白成片、故意颗粒均可能完全满足。T5 可将“色彩意图可读”和“相对标靶的颜色准确性”分开，后者无参考为 unknown；黑白作品的色准目标可 N/A。

## 3. 可实现的代理，以及什么时候必须弃判

下表只给未来工程候选；单位/窗口/算法版本、有效像素、真实分布与对照均须记录。**下列任何量都不是自动合格线。**

|ID｜观察 / 来源|可记录的量、单位与比较对象|失效条件与转人工的理由|
|---|---|---|
|T1 [S01、R11]|目标 ROI 可信非饱和边缘的 10%–90% 亮度过渡宽度中位数，单位为统一输出尺度的像素；需说明亮度变换、边缘方向、采样数及过冲；看对齐邻帧同位置、同显影和真实纹理保留度。实验室靶标上的 SFR 才按 S01。|纹理少、雾、浅景深故意失焦、强降噪、锐化 halo、运动或缩图均会干扰；无法找到适当边缘则 unknown。EXIF 对焦点仅作区域提示，不证明焦点正确。|
|T2 [S02、R01]|对比主体/背景 ROI 中边缘拖尾方向和长度（输出像素），看同一动作的稳定参照物与相邻帧；可记背景方向集中、主体局部可辨。|单帧现象通常不能归因为手抖/失焦/主体动之一；摇拍、长曝、运动主体与静态背景目的不同。无测量环境不可反推防抖档数。|
|T3 [S03、S09]|若确有线性 RAW 与标定黑白位：按区域、按 CFA 色通道，统计达到指定白位的有效采样数/有效采样总数；记录掩膜及阈值来源。渲染图另报各通道到码值端点的比例；检查邻域层次及 RAW/替代显影是否真的恢复。|镜面、水星点或灯源顶格不等于主体纹理损失；单通道与多通道剪切不是一回事。JPEG 码值不是传感器白位；没有信号/噪声测量链不得给相机动态范围档数。|
|T4 [S03、R12]|非饱和近似均匀 ROI 内，按通道去局部趋势，令 r 为去趋势残差，报 MAD = median(∣r − median(r)∣) 的数值（绝对值符号；记录线性/编码域与单位）；MAD 默认不等于噪声标准差 σ，未经明确分布假设与换算不报告 σ；并同时检同光照、同处理的织物/毛发边缘余量；分别看明度、色度与空间结构。|天然纹理、胶片颗粒、渐变、压缩和重采样易混淆；没有平坦有效区域不算。MAD 小并不代表保真度高，重降噪的蜡感要人工辨。|
|T5 [S04、S05、S06、R13]|有已知色靶、受控照明、参考白、正确颜色变换及匹配的 CIELAB 参考值，才按色块报 ΔE00 中位与高分位（注明选用分位/光源/色块排除法）；无靶时只比稳定同光照连拍的相对漂移或视觉意图。|不假定所有文件是 sRGB；标签缺失/显示链路不明、发光体/镜面、混合光、舞台或有意调色时，不把自然图像偏好叫色准。不设普遍肤色目标。|
|T6 [S07、R11、R14]|最终尺寸观察轮廓过冲/欠冲的相对幅度、渐变台阶和振铃；对适用 DCT 分块的转码，可比网格边界差与错位网格对照。仅在**配准、同尺寸、同颜色定义**的参考对上记录 SSIM 与差图，并人工复核 ROI。|网格可来自砖墙/织物，码率和文件体积不能说明局部质量；SSIM 不是艺术偏好，不能拿两张动作不同的连拍充作参考原件。高保真压缩专用主观试验不可套给一切原片。|
|T7 [S08、S10]|有真实直线/标靶或明确矩形物体及拍摄约束才能量测边缘弯曲；可信轮廓测颜色通道位移（输出像素/相对位置），先排除运动/去马赛克；另记裁后真实有效像素和目标像素比。|透视收敛源于视点，不等于桶/枕形畸变；鱼眼有意。仅 TIFF/EXIF 的 DPI 字段或插值放大不会生成真实细节；无测量参照不出实验室畸变百分比或“一律校直”。|

不要以元数据或假想拍摄过程直接判错。四个不同回答可并存：曝光渲染文件有局部顶格、人审网页已可用、RAW 是否饱和未知、调色好不好看是 E3 的另一个问题。

## 4. 输出、排序与两个冲突实例

建议数据契约（不是已实现的导入格式）：

```json
{"profile":"sports-web-v1","unit":"burst","roi":"ball-hand","intent_source":"editor",
 "view":{"source":"embedded_preview","output_long_edge_px":1600},
 "axis":"T2","state":"scored","grade":3,"evidence_domain":"human","observation_id":"motion-01",
 "cue":"目标尺寸下手球接触清楚，背景有方向性拖影","coverage":"目标可见；RAW未核",
 "confidence":"medium","cause":"undetermined","review_reason":"不要由拖影反推防抖或删除"}
```

- **运动 A/B：** A 背景拖影但手球接触清楚；B 背景与脸更锐，球已离手。若交付为接触瞬间，A 的 T2 可为 3、E4 可为 4；B 的 T1 可为 3/4（有独立证据才给 4），不必“技术总分”压过 A。若编辑要脸部头像，两张可互换角色。
- **舞台 C/D：** 同一灯在两个 JPEG 通道顶格，脸部衣料细节可辨；有嵌入预览没有 RAW。可记输出亮源局部剪切、RAW 状态 unknown。若宣传海报要求灯具字标，则该区域变成关键 ROI；皮肤并无已知中性参考，T5 色准 unknown。不能把未知解作人像曝光失败。
- **默认不聚合。** 输出七维向量、有效项名单、未知原因、关键区与置信。先比较同一场次/用途/输出的目标表现；关键项目 unknown、前两张差异不可判或新域不熟悉，就显示并列保留/人工候选。可比但判断相同才是真平局；不可比和分歧各别统计。可参照[美学 §4 的无权 Pareto 提示](PHOTO_EVALUATION_BENCHMARK.md)（仅同任务重要轴不差且至少一严格好、不吞没必留例外；循环或不连通图保留多候选，不强排序）。多帧融合输入属于另一个成组任务；非“最佳一张”的外延 [R30]。需要项目内部排序时，只在独立标注场次校准的 profile 内应用经审查的偏序/优先级；不能归一化缺失项强行生成跨场次百分制。保持人工星标、保护和原件；不自动删除、移走或压缩照片。
- **比赛例如何用：** PPA 2027 IPC 首轮技术占最高 25/100，另三项独立；World Press Photo 2027 评的是视觉/故事等，真实性另经材料核验；WPY 本届野生题材还问伦理与编辑条件；RPS 2027 Associate 看整体。它们只说明“技术为目的服务、资格另记”，不提供本表的阈值。官方逐条映射：[赛事和专业来源 C01–C07](PHOTO_EVALUATION_BENCHMARK.md)。不要用模型给“造假/作弊”的结论。

<a id="integration"></a>
## 5. 与 FrameSift 的对应（程序 1.1.2）

|现状：程序 1.1.2|边界与尚未接入的部分|
|---|---|
|[judging.py](src/framesift/judging.py) 逐轴记录人工 0–4 档，按用途分开保存，并记下基准版本；unknown 与 not_applicable 单列，不填中值，不给总分。程序只给“有疑点”“未见异常”等线索，不评档；同一现象只记在一条轴上。旧表的估分和题材权重已移除。|旧标准 2=完成基本要求，新基准 3=达成交付，不直接同分映射或加一升级；旧 A–F 档照原样显示，须依据证据重评。T5–T7 基本靠人看：程序没有色彩参考，也不测伪影和几何误差。每轴的 ROI、观看条件、置信度和文字证据尚未记录。|
|1.1.2 之后的开发版在各轴旁显示已有代理的数值与同组中位：T1 主体细节（另列同组名次）、T2 最弱／最强方向清晰度比、T3 主体近白近黑比例、T4 噪声估计、T5 色彩丰富度、T7 原图像素。|都是 scene_proxy：无标定、无合格线，不映射为 0–4，也不用于排序或标记。T6 没有测量。|
|[review.py](src/framesift/review.py) 的 detail 是需有纹理的局部细节代理；[afpoint.py](src/framesift/afpoint.py) 读取对焦区线索；[afsharp.py](src/framesift/afsharp.py) 提供 RAW 同组 ROI 相对提示。|同组至少三张可比才使用现有相对提示、落后同伴半档的标志是既有启发式，不是 T1 合格线或确认失焦，绝不独立更改标记。|
|[composition.py](src/framesift/composition.py) 的构图描述不同于旧表 D 的粗估；[culling.py](src/framesift/culling.py) 保留人工选择。[evaluation.py](src/framesift/evaluation.py) 可核验主体区域/焦点评估。|框重叠可评定位，不是照片价值或单一正确裁切；现有模块不证明七个维度可靠。§3 的候选测量没有随 1.1.2 新增，§6 的验收也未执行。|

<a id="validation"></a>
## 6. 怎样校准并知道是否值得启用

**以下是待执行的验收方案，不是实测结果。** 观察者、刺激与任务都会影响判断 [S11]；一个跨库结果或模型平均分不是本项目的人审真值 [R12–R18]。

1. **先冻结任务、锚点与拆分。** 按场次/连拍分组，RAW+JPEG、同底片裁切/显影/压缩衍生全入同一分区。要断言跨摄影者泛化就按摄影者分开，另保留未见设备/题材/输出试验；校准与最终测试独立，避免同内容泄漏 [R16]。跨公开集先核原始图 ID、文件哈希和近重复/裁切/显影人工复核，按内容簇分区；PARA 论文 PDF 第4页列出从 Unsplash/SPAQ/KonIQ-10k 等引入约3000图 [R18]；AAAI 2026 BI-SQA 由 Triage/SPAQ 重构 [R30]。无法排除模型/预训练来源重叠须明示，不能称独立外测。分层覆盖舞台/人像、肤色和光照表现、多主体、野生/运动摇拍、安静风景、低纹理或后期创意。只用获授权、许可清楚的样本；参考图像不随文档分发。不可推断照片中人物的身份或敏感类别来给个人打分。
2. **先合成、再授权实拍。** 合成方向拖影和不动参照、前/背景分掩膜曝光、已知色块、噪声对纹理/过度降噪、编码前后配对和真实直线，预期“条件不足时弃判”也要测。合成通过不证明实拍有效；人造锐化高分而真实纹理消失应列失败例。场次以匿名 ID 在本地保存，不发照片/EXIF/GPS/姓名到云端，不把受限研究集当产品素材。
3. **盲评设计。** 建议每组至少 3 位独立评审起步（不是 ISO 数目），同一任务卡、同解码/显示/输出，先全图后局部；随机左右/次序，隐藏 EXIF、文件名、模型分和其他人的决定。约 10% 重复对估复测（工程起始值）；允许胜/负/平局/不可比。每位评审留轴分或状态、理由和 ROI；最后另请任务负责人标出必留集合，可多张或空。
4. **量化互评而非造“标准答案”。** 报每轴 0–4 原始分布、分层样本数、unknown/N/A、复测变动及有序 Krippendorff α 与不确定性；两评审可另报有序加权 κ。α/κ 计算仅使用真实有序评分，不将 unknown 或 not_applicable 编为数字；另列评审状态交叉表（scored/unknown/not_applicable）及一致状态占有共同判断记录的比例、未共同评分的数量和原因。若分布无变化致 α 不可定义，报告“不可估计”和原始分布而非报满分。有持续分歧的题材保留多种解读，勿用样本外固定合格线。α/κ 高也可能一致地评价错误构念 [R21]：每轴预声明任务、可接受动作、不可推断属性和独立的正/负对照；可靠性与按用途有效性分别验收，序数意见用分布、胜负和分层而非把平均差当物理量。用评分分布而非仅平均数受到 NIMA 启发 [R17]。
5. **选片效果的分母必须写出。** 报两两胜负一致率=与人审同向对数/可比且人审非平局、有预测胜负对数；同时报这类对占全部标注对的覆盖率及被系统弃判的数量，防靠省略难例提高准确率。对必留集非空的组，Top-k 组覆盖=候选中含至少一张必留的组数/该类组数；必留召回=候选内必留张数/全部必留张数，注明是按张汇总或各组等权。空必留组、平局组单列。有完整可比排序可另报含平局的 Kendall τ-b。分别与“时间首帧”、单锐度和全部保留基线比较。
6. **评价代价与退出条件。** 报本应保留却未进入候选的比率、人工需看多少帧、错误合并组/拆组、计算/观看耗时。按拍摄场次做聚类 bootstrap 的 95% 区间（样本过少明示不稳定），只能解释固定观察员/抽样结构下的场次泛化；若需推广到未见评审/摄影者，留出这些人或使用与交叉设计相符的两向重抽/分层 [R29a]。零漏失场次不能以重抽样 [0,0] 宣称绝对安全：若 n 个独立场次、零事件，二项单侧95%风险上界为 1−0.05^(1/n)（30场约9.5%，帧间非独立）[R29b]，只作样本设计示例，不是发布门槛。列出最差题材/设备/输出及样本数；不以总体均值掩盖失败。选择性决策另报覆盖=系统在预定义全部合格标签比较中给非弃权决定数/分母；条件风险=非弃权错误数/非弃权决定数，真平局、不可比和人评分歧单列，必留漏失另报。预先定义误差事件、分母及校准规则；若将来输出胜负概率，独立报告可靠性图与 Brier 或 log loss、风险–覆盖曲线，不能把证据 high 当0.8概率 [R28]。发布阈值由维护者根据漏掉必留帧的代价在独立校准集预先确定，锁定后外测集不调阈。未知设备、错误分组、关键区域失效、不同审阅者分歧、或未达约定门槛，退回现有人工排序/多帧保留；不要自动删除照片。

## 7. 来源登记及适用范围

N 正式规范/规则（只约束其适用对象）；R 同行评议研究（效果只属其数据、任务、分析）；M 测量/统计方法（迁移需验证）；I 馆藏/策展/作品例（可反驳绝对规则而非验证权重）；P 专业教程、厂商技术说明（使用经验或产品语义）；D 作者数据说明/许可（不是独立结果）；H 本项目提案（未经验证、不借外部权威伪装成科学阈值）。来源类别不是一张照片的等级；同类内还要看是否直接、是否报告局限、是否可重复。

本表 ID 点到[正式参考书目](#references)。相同 R01/R30 对应美学文档同一来源；R18 对应美学 R03a，不应重复作为独立验证。

核验：**2026-12-30 悉尼（UTC 12-29）**。标准均核对发行方**公开目录、摘要、版次/阶段**；未购阅或宣称核验全部受版权保护的测试条款。这里不复制标准方法，若将来做合规声明须取得正式现行文本及相应设备。未标网页日期不代表最近发表。研究/器材数据的规模不构成本项目保证。

|ID|一手来源 / 版本|采用什么；不采用什么|
|---|---|---|
|[S01](#ref-s01)|[ISO 12233:2024](https://www.iso.org/standard/88626.html)，第 5 版；[Amd 1 项目页](https://www.iso.org/standard/93629.html)，核查时 under publication|测相机分辨率/SFR；未发布修订不视作生效条款。自然边缘代理不作 ISO 数字。|
|[S02](#ref-s02)|[ISO 20954-1:2026](https://www.iso.org/standard/91285.html)，第 2 版，光学防抖测量|受控测量系统表现；不由单帧拖影反推防抖档数。|
|[S03](#ref-s03)|[ISO 15739:2023](https://www.iso.org/standard/82233.html)，第 4 版|噪声随信号、动态范围的相机测量；自然残差绝非传感器标定结果。|
|[S04](#ref-s04)|[ISO 17321-1:2012](https://www.iso.org/standard/56537.html)，2022 复审确认现行|数字相机色彩表征的刺激与测量条件；用户偏好不是色度误差。|
|[S05](#ref-s05)|[ISO/CIE 11664-6:2022](https://www.iso.org/standard/82662.html)|成对 CIELAB 物体色的 CIEDE2000；不是无参考颜色正确性指标。|
|[S06](#ref-s06)|[International Color Consortium · ICC Specifications](https://www.color.org/icc_specs2/)，ICC.1:2022，v4.4|颜色配置与转换语境；无描述的图像不得直接当标准 sRGB 参考。|
|[S07](#ref-s07)|[ISO/IEC 29170-3:2026](https://www.iso.org/standard/90208.html)|高保真编码图像的主观评价；不将专用压缩测试等同于一般原片评价。|
|[S08](#ref-s08)|[ISO 17850:2015](https://www.iso.org/standard/60819.html)，[修订项目](https://www.iso.org/standard/93631.html)|相机几何畸变测量；同一修订项目入口不同抓取结果出现 CD/DIS 阶段标示不一致，现阶段不据此断言确切阶段；修订项目不是已正式发布替代，须复核发布记录，风格透视也不是测量结果。|
|[S09](#ref-s09)|[Adobe · Lightroom Classic: import options / previews](https://helpx.adobe.com/lightroom-classic/desktop/import-photos/photo-video-import-options.html)，厂商在线帮助，按核查日页面|嵌入预览和应用生成预览须区分；不据此推断任意显影的真值。|
|[S10](#ref-s10)|[ISO 19084:2015](https://www.iso.org/standard/63894.html)|横向色位移的测量；不提供本项目通用可接受阈值。|
|[S11](#ref-s11)|[ISO 20462-1:2005](https://www.iso.org/standard/38330.html)，第 1 版，2025 复审确认现行|心理物理实验的因素；不能把本提案的评审人数、等级等说成 ISO 要求。|
|[S12](#ref-s12)|[FADGI · Technical Guidelines for Digitizing Cultural Heritage Materials](https://www.digitizationguidelines.gov/guidelines/digitize-technical.html)，2023 第 3 版|文化藏品复制的特定工作流与目标；其星级不套给街拍、运动或私人影像。|
|[R01](#ref-r01)|[Chang 等 · Automatic Triage for a Photo Series](https://collaborate.princeton.edu/en/publications/automatic-triage-for-a-photo-series/)，ACM TOG / SIGGRAPH 2016，DOI 10.1145/2897824.2925908（[作者项目页](https://pixl.cs.princeton.edu/pubs/Chang_2016_ATF/index.php)；[作者预印本](https://gfx.cs.princeton.edu/gfx/pubs/Chang_2016_ATF/chang2016-triage-preprint.pdf#page=1) 为备用入口）；美学文档另列 Wang 等 TIP 卷 29|连拍以组与人选为比较单位，不据论文的百分数设置 FrameSift 门槛。|
|[R11](#ref-r11)|[Marziliano 等 · Perceptual blur and ringing metrics: application to JPEG2000](https://www.sciencedirect.com/science/article/abs/pii/S0923596503000924)，Signal Processing: Image Communication 2004，DOI 10.1016/j.image.2003.08.003（出版社索引摘要）|边缘/振铃可作局部线索，原情境是 JPEG2000；本文探针并非论文或 ISO 的复刻。|
|[R12](#ref-r12)|[Fang 等 · Perceptual Quality Assessment of Smartphone Photography](https://openaccess.thecvf.com/content_CVPR_2020/papers/Fang_Perceptual_Quality_Assessment_of_Smartphone_Photography_CVPR_2020_paper.pdf)，CVPR 2020；[KonIQ-10k，作者数据库](https://database.mmsp-kn.de/koniq-10k-database.html)，TIP 2020|手机研究区分亮度/色彩鲜艳度/对比/噪声/清晰度；不同数据域不保证迁移到用户 RAW 或连拍；PARA 重用 SPAQ/KonIQ 的部分源图、BI-SQA 重构 Triage/SPAQ，不能拿这些名称当独立外测 [R18、R30]。|
|[R13](#ref-r13)|[Plokhotnyuk 等 · Beyond distortions](https://pubmed.ncbi.nlm.nih.gov/42365044/)，Scientific Reports，2026-06-27，DOI 10.1038/s41598-026-54744-1（PubMed 核对，未独立打开出版站）|同底图多种渲染可有不同主观偏好；偏好不是退化或对靶色差。|
|[R14](#ref-r14)|[Wang、Bovik、Sheikh、Simoncelli · SSIM](https://www.cns.nyu.edu/~lcv/ssim/)，IEEE TIP 2004|全参考结构相似度；不能给没有参考的原片定优劣。|
|[R15](#ref-r15)|[Chahine 等 · An Image Quality Assessment Dataset for Portraits](https://openaccess.thecvf.com/content/CVPR2023/papers/Chahine_An_Image_Quality_Assessment_Dataset_for_Portraits_CVPR_2023_paper.pdf)，CVPR 2023；[作者使用条件](https://github.com/DXOMARK-Research/PIQ2023/blob/master/README.md)|人像 ROI、目标曝光与细节可分开做配对判断；智能手机场景、使用条款限制，未复制/下载该数据。|
|[R16](#ref-r16)|[Götz-Hahn、Hosu、Saupe · Critical analysis on the reproducibility of visual quality assessment using deep features](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0269715)，PLOS ONE 2022|同内容跨划分会造成泄漏风险；测试集按内容/场次隔离。|
|[R17](#ref-r17)|[Talebi、Milanfar · NIMA: Neural Image Assessment](https://research.google/pubs/nima-neural-image-assessment/)，IEEE TIP 2018；[Krippendorff · Computing Krippendorff’s Alpha-Reliability](https://www.asc.upenn.edu/sites/default/files/2021-03/Computing%20Krippendorff%27s%20Alpha-Reliability.pdf)，University of Pennsylvania 方法文档|评分分布与一致性；本文件的配对盲测协议和门槛不归属于作者。|
|[R18](#ref-r18)|[Yang 等 · Personalized Image Aesthetics Assessment With Rich Attributes](https://openaccess.thecvf.com/content/CVPR2022/papers/Yang_Personalized_Image_Aesthetics_Assessment_With_Rich_Attributes_CVPR_2022_paper.pdf)，CVPR 2022|角色、主观偏好与难度不能由数字代理包办；不学习或推断用户敏感信息。|
|[R19](#ref-r19)|R19 · R（见参考书目）|T1：自然边缘SFR估计有可验证研究方法，简易边宽代理不等于其方法。|
|[R20](#ref-r20)|R20a · R（见参考书目）；R20b · R（见参考书目）|T1/T4：自然图估MTF/NPS和降噪行为的条件性证据；锐化与平滑可并存。|
|[R21](#ref-r21)|R21a · M（见参考书目）；R21b · M（见参考书目）|全部有序等级与对应效度；无等距加权、多轴原值求均值验证，可靠性不等于适用效度。|
|[R22](#ref-r22)|R22 · M（见参考书目）|成对比较中的平局建模；不可比与循环另记。|
|[R23](#ref-r23)|R23 · R（见参考书目）|无参考模型的域迁移风险；总分不可强行映射到各技术轴。|
|[R27](#ref-r27)|R27 · R（见参考书目）|观看尺寸改变人审与模型表现，需要固定记录。|
|[R28](#ref-r28)|R28a · M（见参考书目）；R28b · M（见参考书目）|预先校准概率与选择性弃权的风险/覆盖；不是对本项目准确率的实测。|
|[R29](#ref-r29)|R29a · M（见参考书目）；R29b · M（见参考书目）|分层/聚类/交叉评审抽样和零失败风险的估计边界。|
|[R30](#ref-r30)|R30 · R（见参考书目）|多帧后处理与挑片的评价对象不同；同源研究集需排重。|
|[S13](#ref-s13)|S13a · M（见参考书目）；S13b · M（见参考书目）|全轴测量不确定度与规格的决策风险；缺测量模型不得宣称符合或给概率。|
|[S14](#ref-s14)|S14a · N（见参考书目）；S14b · N（见参考书目）|T3：OECF在实验室需输入曝光与输出响应；单张码值非相机标定；未刊修订不套。|
|[S15](#ref-s15)|S15a · N（见参考书目）；S15b · N（见参考书目）|T1/T4：周期与随机纹理测量条件；非任意自然图的保真阈值。|
|[S16](#ref-s16)|S16a · P（见参考书目）；S16b · P（见参考书目）|T3：DNG版本/代理/线性化/黑白位，解码字段来源不等同独立标定。|
|[S17](#ref-s17)|S17 · N（见参考书目）|T5：场景/输出等图像状态和色彩编码；非真实场景色证明。|
|[S18](#ref-s18)|S18 · N（见参考书目）|T3/T4：相机曝光指数/感光度的规范含义；非照片质量代理。|
|[S19](#ref-s19)|S19a · N（见参考书目）；S19b · N（见参考书目）|盲评：受控比较/标尺标准语境，不能把本地0–4叫JND或等距。|
|[S20](#ref-s20)|S20a · N（见参考书目）；S20b · N（见参考书目）|显示与反射/透射、色彩软打样对应不同观看条件。|

## 8. 维护与变更记录

建议每月复核（遇赛事换届、标准正式更新或重要外测可提前核查）。每轮先查标准目录是否现行、修订是否真正发布、赛季条款有无切换，再查近期独立验证/跨设备外测。登记日期、直接链接、旧/新版差异和触及的轴。访问失败或只有摘要则缩小/暂缓结论，留下待核项而不填假设；若只换 URL、纠正引文或说明而不改量尺时补丁更新，新增独立适用域时小版更新，定义/锚点/归一化及排序含义变更则升主版并重标、复测。新增研究集先核许可，不复制私人图/坐标/元数据；报告仅含匿名聚合样本或经授权示例。

**版本记录：**
- **1.1.2 / 2026-12-30**：说明更新。§5 补记程序显示的代理数值及其边界；量尺、锚点、归一化和排序规则未改。
- **1.1.1 / 2026-12-30**：说明勘误。§5 由实现前审查改为程序 1.1.2 的接入情况，并更新开头的过时说明；量尺、锚点、归一化、排序规则和引文未改，已有评分不须重评。
- **1.1.0 / 2026-12-30**：二轮研究与正式书目；新增可比门、任务/置信/测量与统计区间、序数与构念检验，补RAW/色彩配置、纹理及观看实验条件和跨数据集泄漏、多帧用途案例。本次仅文档，不改变代码、规则版本或证据域标签。最终独立只读验收（2026-12-30）无阻断问题；补录 ISO 20462-2 技术勘误目录，不宣称阅读其付费条款全文。
- **1.0.1 / 2026-12-30**：据独立复核，明确实测须关联任务/容差、跨轴观察 ID、MAD 的定义与边界、评分与状态一致性分开，核实来源标识并标注修订阶段的不一致；不改变已有软件或声称完成标定。
- **1.0.0 / 2026-12-30**：首次把受控测量、参考对、无参考代理与人审分开；建立 T1–T7、证据降级、连拍验收与回退策略。未在真实用户片库校准，未宣布合规、自动淘汰或软件指标提升。

## 9. 第二轮技术命题验证账本

### 9.1 从测量条件和任务预测分开设计

|命题（对应轴）|直接证据与边界|FrameSift 约束和待证伪点|
|---|---|---|
|TT01 受控量不等于交付等级（全部）|ISO 公开范围 + [S13](#ref-s13) JCGM 指标与符合性、测量模型；[R21](#ref-r21) 序数与构念效度；[S19](#ref-s19) 实验三联比较/质量标尺有特定心理物理条件。|独立记录测量模型、标定、任务容差和验证链；无这三者只报代理/待核。把 0–4 档差 1 解释为同一个物理单位或 JND（刚可辨差异）为无根据。|
|TT02 交付视角决定可见性（全部）|[R27](#ref-r27) Konx 跨分辨率显示人审/模型依赖尺度；[S20](#ref-s20) 反射/透射观看和色彩打样显示的规范对象不同，[S12](#ref-s12) 文化藏品复制指南的星级不套给普通拍片。|屏幕/打印分别锁定显示实体尺寸、像素、距离、环境和颜色链；非受控软打样不可宣称 ISO 印刷观看条件合格。缺参数降置信，不设“放大越多越好”。|
|TT03 边缘锐不代表真实纹理（T1/T4）|[R19](#ref-r19) 自然场景边缘经严选及实测关联才估 e-SFR；[S15](#ref-s15) 周期/随机纹理的受控测量；[R20](#ref-r20) 自然场景与噪声场研究说明处理依赖。|用固定尺度多种纹理、边缘和过锐对照，必须报告纹理与 halo；边宽变窄而实际细纹消失时，单锐度排序失效。不能宣称简单边宽是 ISO 12233 方法。|
|TT04 传感器/显影混淆（T3/T4）|[S14](#ref-s14) OECF 输入曝光与输出响应；[S16](#ref-s16) DNG/解码字段、线性化、白/黑位与代理差异；[S18](#ref-s18) ISO speed 和曝光指数的特定定义。|未知解码域不得判传感器不可恢复；有受控靶才说响应或相机性能。JPEG顶格、EXIF ISO、RAW文件扩展名均不能直接作为实际曝光/噪声判断。|
|TT05 色彩偏好不等于物体色误差（T5、E3）|[S17](#ref-s17) 图像状态的色彩编码；S04/S05/S06、R13 区分色度及渲染；[R15](#ref-r15) 手机人像研究无 DSLR 对照，未对所有内容建立色彩真值。|源参考白、明确光源、配置和图像状态齐全才谈 ΔE00；比较偏好则明确任务，不设肤色/饱和规则。审美结论参见美学 EA04。|
|TT06 模型总分不能拆成诊断标签（全轴）|[R23](#ref-r23) WACV 2026 不同多模态骨干/适配与库中表现差异，仅数据集语境；[R28](#ref-r28) 分布迁移与拒绝决策研究来自分类任务。|先校准用途/域，记录只能支持的变量；未知设备、RAW/OOD、人审冲突均允许弃权。从通用综合 NR-IQA 强行输出 T1–T7 不能代替标注验证。|
|TT07 自然图域与数据重叠（全轴）|[R16] 重现性与泄漏；[R18] PARA 源图重用；[R30](#ref-r30) BI-SQA 有 Triage/SPAQ 重构及非真实时间连拍。|跨库 != 跨域；保护整场/摄影者/源图簇。模型数据来源未知写限制，合成与受控对照仅验证测量/失效行为，真实相机连拍另测。|
|TT08 多帧融合非单帧质量选择（T1–T4/T7）|[R30](#ref-r30) AAAI 2026，7346序列、45827图片、191572标签；作者区别单帧、相册挑选、多帧下游输出/移除帧贡献。|保留 HDR 曝光、降噪/超分互补帧而非删弱帧；为每个 task_mode 独立检查序列覆盖、组错误、动作/配准风险和目标输出。论文的自动成绩不是本项目验收线。|
|TT09 不确定度和漏选风险不能藏在一数字|[S13](#ref-s13) 量测/规格；[R29](#ref-r29) 交叉依赖与零事件风险；[R22](#ref-r22) 成对比较可建模真平局，不是强制胜负。|依任务定义区间与风险覆盖（§6），报告评审分歧和弃权；不同区间别混；不能按平均总等级调阈值，更不能低分删除。|

### 9.2 可复现探针数据记录（工程候选，不承诺已实现或经校准）

- **观看条件（全部）**：记录实体显示宽 W、视距 d（同单位）、实际呈现水平像素 N（裁后且实际显示，不是文件头）。视角 θ=2×atan(W/(2d))×180/π（度），平均 pixels-per-degree=N/θ；大视角位置依赖，平均值不是全局恒定；缺实体尺寸/视距不计算。打印分别报告有效源样本 N_source / 素材承诺宽度（英寸）的 PPI 与插值后的像素数，DPI 元数据不能新增细节。
- **T1 局部边宽**：可比较的边需有可信低/高平台、固定亮度域与方向、单调跨越且非饱和。报告输出像素的单条 w_i = abs(x90−x10)，全ROI有效边数、median、IQR 与采样方向；高光、邻近纹理、振铃严重、不足采样则弃权。锐化可能令边宽减少，必须另看纹理及 halo。
- **T2 运动观测**：只在可靠可辨的实际拖尾测量长度与轴向（0°–180°），记录主体/背景及采样可信度；自然纹理方向不是运动点扩散函数，单帧仍无法唯一归因。
- **T3 原始采样**：记录 container；区分 native_raw / proxy_dng / linear_dng；DNG 不保证马赛克或原分辨率。只有可确认线性化 L、各采样位置黑位 B(p)、白位 W(p)、同一标定/有效未遮挡非坏点域且 W>B 才计算未裁剪 x(p)=(L(code_p)−B(p))/(W(p)−B(p))。按 CFA 通道、ROI 和有效采样总数报告近白位比例；near-white 的容差来源及区域屏蔽必须记录。白位未确认则只能记候选；黑位下不自动判缺陷。Bayer 不同色样并非同一像素，单/多通道共同剪切需要明确邻域映射，否则各自分报。不要把解码器后处理 maximum 或文件 data_maximum 当标定白位。
- **T4 噪声与纹理**：局部去趋势 MAD 按 §3；另报有效面积、亮度分层、窗核、处理及空间关联。若有已配准、同静态信号同处理且独立等方差的两次曝光，可用 (I1−I2)/√2 的方差估随机噪声；运动连拍、自然变化、相关/系统性噪声不适用。低 MAD 与硬边强化可能同时屏蔽真实纹理，不推相机信噪比。
- **T5 颜色链**：记录源编码/传递函数、实际使用 profile 及哈希、目标 profile、色彩管理模块 CMM、rendering intent/白点适配、HDR或SDR、场景/输出图像状态。ICC 变换可能是偏好渲染，不证明场景真实颜色。仅固定且匹配的实物色靶参考才报 ΔE00；单张渲染色偏候选不是色度误差。
- **T6/T7 渲染及输出**：边缘可信高低平台 H>L 且固定域，过冲 h+=max(0,max(edge)−H)/(H−L)，欠冲 h−=max(0,L−min(edge))/(H−L)；真实图案/过锐均可能如此，需对照。JPEG DCT网格需原生坐标/块相位，裁切缩图改变相位，HEIF或其他编码不可盲套；砖纹假阳性。几何应有参照，原生有效采样独立于插值像素；不以透视或桶变指称所有非标准构图。

### 9.3 置信及验收条件

分别保存（a）测量输入/仪器/标定和数值重复性，含单位、来源与区间；（b）自然 ROI、处理、算法适用程度和失败原因；（c）评审理由、意见分布与复评；（d）按抽样设计计算的泛化区间，若未来有概率模型再单独校准。不能将 a–d 平均为“95%可信”。

当任务预声明容差、且测量及对应域有效时，作为保守工程方案：测量不确定区间完全在容差内才支持该项用途；跨界需复核，不确定时不宣称 ISO 合格。比较真正等距的测量值优先对配对差 Δ=x_A−x_B 估区间，不能仅看两个独立区间是否重叠；0–4 不是等距，绝不如此相减。测量区间 ≠ 按场次泛化 CI ≠ 评审分布；数据域超出校准范围须退回人工。所有方案以不淘汰应保留帧、证据可追溯及实际交付目标为主；当前均未执行。

<a id="references"></a>
## 10. References / 参考书目

参考书目采用统一作者/机构、日期/版次、原标题、刊物或发布者、DOI（可核实者）或稳定 URL、具体核查范围的格式。**全部条目核查日：2026-12-30（Sydney；UTC 2026-12-29，含当天两轮研究）**。无公开日期或尚不能确认的页码、DOI、作者全名不猜；作者依可核实正式书目署名（部分为首字母）。同一研究的作者页、摘要、预印本、正式版为一个条目的不同入口，不重复计作独立证据；同一来源组含不同材料时用 a/b/c 子号。动态规则须以该届正式页及后续版本为准；参考入口可访问不等于取得完整条款或图像授权。

<a id="ref-r01"></a>

- **R01** [R] Huiwen Chang, Fisher Yu, Jue Wang, Douglas Ashley, Adam Finkelstein. (2016). *Automatic Triage for a Photo Series*. ACM Transactions on Graphics 35(4), Article 148 (SIGGRAPH). DOI 10.1145/2897824.2925908。 [Chang 等 · Automatic Triage for a Photo Series](https://collaborate.princeton.edu/en/publications/automatic-triage-for-a-photo-series/)；[作者项目页](https://pixl.cs.princeton.edu/pubs/Chang_2016_ATF/index.php)；[作者预印本](https://gfx.cs.princeton.edu/gfx/pubs/Chang_2016_ATF/chang2016-triage-preprint.pdf#page=1)。核查级别/定位：首要研究对象为近冗余系列；查作者预印本，机构网页直达曾不稳。

<a id="ref-r11"></a>

- **R11** [R] Pina Marziliano, Frederic Dufaux, Stefan Winkler, Touradj Ebrahimi. (2004). *Perceptual blur and ringing metrics: application to JPEG2000*. Signal Processing: Image Communication 19(2), pp. 163–172. DOI 10.1016/j.image.2003.08.003。 [Marziliano 等 · Perceptual blur and ringing metrics: application to JPEG2000](https://www.sciencedirect.com/science/article/abs/pii/S0923596503000924)。核查级别/定位：出版社摘要/节选：Artifacts and metrics、Experiments and results。

<a id="ref-r12"></a>

- **R12a** [R] Yuming Fang, Hanwei Zhu, Yan Zeng, Kede Ma, Zhou Wang. (2020). *Perceptual Quality Assessment of Smartphone Photography*. Proceedings of CVPR 2020, IEEE pp. 3674–3683（CVF 开放版 pp. 3677–3686）。 DOI 10.1109/CVPR42600.2020.00373。 [Fang 等 · Perceptual Quality Assessment of Smartphone Photography](https://openaccess.thecvf.com/content_CVPR_2020/papers/Fang_Perceptual_Quality_Assessment_of_Smartphone_Photography_CVPR_2020_paper.pdf)。核查级别/定位：会议公开论文；SPAQ，66 手机/11,125 图；不是本地 RAW 评分。
- **R12b** [R] Vlad Hosu, H. Lin, T. Sziranyi, Dietmar Saupe. (2020). *KonIQ-10k: An Ecologically Valid Database for Deep Learning of Blind Image Quality Assessment*. IEEE Transactions on Image Processing 29, pp. 4041–4056. DOI 10.1109/TIP.2020.2967829。 [KonIQ-10k，作者数据库](https://database.mmsp-kn.de/koniq-10k-database.html)；[PubMed 摘要](https://pubmed.ncbi.nlm.nih.gov/31995493/)。核查级别/定位：作者库引用信息及书目摘要；跨域差异；未下载数据。

<a id="ref-r13"></a>

- **R13** [R] Vsevolod Plokhotnyuk, Artyom Panshin, Nikola Banić, Simone Bianco, Michael Freeman, Egor Ershov. (2026-06-27). *Beyond distortions: a benchmark for subjective evaluation of image rendering quality*. Scientific Reports 16, Article 30104. DOI 10.1038/s41598-026-54744-1。 [Plokhotnyuk 等 · Beyond distortions](https://pubmed.ncbi.nlm.nih.gov/42365044/)；[正式参考版](https://www.nature.com/articles/s41598-026-54744-1_reference.pdf#page=1)。核查级别/定位：PubMed 元数据/摘要、出版社索引与参考版；正文入口曾不稳，非据此取得数据使用权。

<a id="ref-r14"></a>

- **R14** [R] Zhou Wang, Alan C. Bovik, Hamid R. Sheikh, Eero P. Simoncelli. (2004). *Image Quality Assessment: From Error Visibility to Structural Similarity*. IEEE Transactions on Image Processing 13(4), pp. 600–612. DOI 10.1109/TIP.2003.819861。 [Wang、Bovik、Sheikh、Simoncelli · SSIM](https://www.cns.nyu.edu/~lcv/ssim/)。核查级别/定位：作者项目说明与论文引用：Suggested Usage；全参考。

<a id="ref-r15"></a>

- **R15a** [R] Nicolas Chahine, Ana-Stefania Calarasanu, Davide Garcia-Civiero, Théo Cayla, Sira Ferradans, Jean Ponce. (2023). *An Image Quality Assessment Dataset for Portraits*. IEEE/CVF CVPR 2023. DOI 10.1109/CVPR52729.2023.00961。 [Chahine 等 · An Image Quality Assessment Dataset for Portraits](https://openaccess.thecvf.com/content/CVPR2023/papers/Chahine_An_Image_Quality_Assessment_Dataset_for_Portraits_CVPR_2023_paper.pdf)。核查级别/定位：开放论文（§3.2、PDF 第4页）；手机肖像的相对比较；排除 DSLR，不是身份识别。
- **R15b** [D] DXOMARK Research（作者发布库）. *PIQ2023 — README*. CVPR 2023 配套研究数据及说明，在线版本日期随仓库。 [作者使用条件](https://github.com/DXOMARK-Research/PIQ2023/blob/master/README.md)。核查级别/定位：使用条件；不可据论文开放性推断商业训练授权。

<a id="ref-r16"></a>

- **R16** [R] Franz Götz-Hahn, Vlad Hosu, Dietmar Saupe. (2022-08-16). *Critical analysis on the reproducibility of visual quality assessment using deep features*. PLOS ONE 17(8), e0269715. DOI 10.1371/journal.pone.0269715。 [Götz-Hahn、Hosu、Saupe · Critical analysis on the reproducibility of visual quality assessment using deep features](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0269715)。核查级别/定位：公开论文的数据泄漏与重现实验。

<a id="ref-r17"></a>

- **R17a** [R] Hossein Talebi, Peyman Milanfar. (2018). *NIMA: Neural Image Assessment*. IEEE Transactions on Image Processing 27(8), pp. 3998–4011. DOI 10.1109/TIP.2018.2831899。 [Talebi、Milanfar · NIMA: Neural Image Assessment](https://research.google/pubs/nima-neural-image-assessment/)。核查级别/定位：作者机构摘要；预测意见分布。
- **R17b** [M] Klaus Krippendorff. *Computing Krippendorff’s Alpha-Reliability*. University of Pennsylvania, Annenberg School for Communication；日期以原文标记为准，文档路径日期不冒充发表年。 [Krippendorff · Computing Krippendorff’s Alpha-Reliability](https://www.asc.upenn.edu/sites/default/files/2021-03/Computing%20Krippendorff%27s%20Alpha-Reliability.pdf)。核查级别/定位：方法文档；有序等级与缺失值处理；不等于效度。

<a id="ref-r18"></a>

- **R18** [R] Yuzhe Yang, Liwu Xu, Leida Li, Nan Qie, Yaqian Li, Peng Zhang, Yandong Guo. (2022). *Personalized Image Aesthetics Assessment With Rich Attributes*. Proceedings of CVPR 2022, pp. 19861–19869. DOI 10.1109/CVPR52688.2022.01924。 （对应美学文档 R03a，同一论文。） [Yang 等 · Personalized Image Aesthetics Assessment With Rich Attributes](https://openaccess.thecvf.com/content/CVPR2022/papers/Yang_Personalized_Image_Aesthetics_Assessment_With_Rich_Attributes_CVPR_2022_paper.pdf)。核查级别/定位：正式会议开放论文；PARA；数据来源 §3、PDF 第4页。

<a id="ref-r19"></a>

- **R19** [R] O. van Zwanenberg, S. Triantaphillidou, R. B. Jenkin, A. Psarrou. (2021). *Estimation of ISO12233 Edge Spatial Frequency Response from Natural Scene Derived Step-Edge Data*. Journal of Imaging Science and Technology 65(6), 060402-1–16. DOI 10.2352/J.ImagingSci.Technol.2021.65.6.060402。 [来源](https://doi.org/10.2352/J.ImagingSci.Technol.2021.65.6.060402)。核查级别/定位：自然场景估计须严格边缘筛选与实测对照；不可将简易探针称为ISO。

<a id="ref-r20"></a>

- **R20a** [R] E. Fry, S. Triantaphillidou, R. Jenkin, R. Jacobson. (2019). *Validation of Modulation Transfer Functions and Noise Power Spectra from Natural Scenes*. Journal of Imaging Science and Technology 63(6), 060406-1–11. DOI 10.2352/J.ImagingSci.Technol.2019.63.6.060406。 [来源](https://doi.org/10.2352/J.ImagingSci.Technol.2019.63.6.060406)。核查级别/定位：特定已验证场景模型非任意连拍适用。
- **R20b** [R] N. L. Koren. (2021). *Using images of noise to estimate image processing behavior for image quality evaluation*. IS&T Electronic Imaging, IQSP XVIII, 217-1–217-6. DOI 10.2352/ISSN.2470-1173.2021.9.IQSP-217。 [来源](https://doi.org/10.2352/ISSN.2470-1173.2021.9.IQSP-217)。核查级别/定位：噪声图估处理行为的技术研究。

<a id="ref-r21"></a>

- **R21a** [M] T. M. Liddell, J. K. Kruschke. (2018). *Analyzing ordinal data with metric models: What could possibly go wrong?* Journal of Experimental Social Psychology 79, pp. 328–348. DOI 10.1016/j.jesp.2018.08.009。 [来源](https://www.sciencedirect.com/science/article/abs/pii/S0022103117307746)。核查级别/定位：统计方法研究/出版摘要；序数与等距量尺不同。
- **R21b** [M] S. Messick. (1995). *Validity of psychological assessment: Validation of inferences from persons’ responses and performances as scientific inquiry into score meaning*. American Psychologist 50(9), pp. 741–749. DOI 10.1037/0003-066X.50.9.741。 [来源](https://www.ets.org/research/policy_research_reports/publications/article/1995/buwh.html)。核查级别/定位：教育心理测量迁移的参考；非摄影标准。

<a id="ref-r22"></a>

- **R22** [M] R. R. Davidson. (1970). *On Extending the Bradley-Terry Model to Accommodate Ties in Paired Comparison Experiments*. Journal of the American Statistical Association 65(329), pp. 317–328. DOI 10.1080/01621459.1970.10481082。 [来源](https://www.tandfonline.com/doi/abs/10.1080/01621459.1970.10481082)。核查级别/定位：成对判断允许平局的模型方法；不规定不可比决策。

<a id="ref-r23"></a>

- **R23** [R] A. Yadav, T. D. Huy, L. Liu. (2026). *Revisiting Vision-Language Foundations for No-Reference Image Quality Assessment*. IEEE/CVF WACV 2026, pp. 5416–5425. DOI 10.1109/WACV61042.2026.00525。 [公开论文](https://openaccess.thecvf.com/content/WACV2026/papers/Yadav_Revisiting_Vision-Language_Foundations_for_No-Reference_Image_Quality_Assessment_WACV_2026_paper.pdf#page=1)；[作者实现](https://github.com/drkkgy/NR_IQA_AGM)。核查级别/定位：会议论文/作者实现；不同域及适配下模型表现不同。

<a id="ref-r27"></a>

- **R27** [R] O. Wiedemann, V. Hosu, S. Su, D. Saupe. (2023). *Konx: cross-resolution image quality assessment*. Quality and User Experience 8, 8. DOI 10.1007/s41233-023-00061-8。 [来源](https://doi.org/10.1007/s41233-023-00061-8)。核查级别/定位：跨分辨率人审与模型尺度依赖。

<a id="ref-r28"></a>

- **R28a** [M] Y. Ovadia, E. Fertig, J. Ren, Z. Nado, D. Sculley, S. Nowozin, J. Dillon, B. Lakshminarayanan, J. Snoek. (2019). *Can you trust your model’s uncertainty? Evaluating predictive uncertainty under dataset shift*. NeurIPS 32。 [来源](https://proceedings.neurips.cc/paper/2019/hash/8558cb408c1d76621371888657d2eb1d-Abstract.html)。核查级别/定位：分类任务中的分布迁移/不确定性，不是照片模型的实际性能。
- **R28b** [M] Y. Geifman, R. El-Yaniv. (2019). *SelectiveNet: A Deep Neural Network with an Integrated Reject Option*. ICML, PMLR 97, pp. 2151–2159。 [来源](https://proceedings.mlr.press/v97/geifman19a.html)。核查级别/定位：方法研究；风险与覆盖权衡。

<a id="ref-r29"></a>

- **R29a** [M] A. B. Owen. (2007). *The pigeonhole bootstrap*. Annals of Applied Statistics 1(2), pp. 386–411. DOI 10.1214/07-AOAS122。 [来源](https://projecteuclid.org/journals/annals-of-applied-statistics/volume-1/issue-2/The-pigeonhole-bootstrap/10.1214/07-AOAS122.full)。核查级别/定位：交叉依赖的重抽样方法。
- **R29b** [M] J. A. Hanley, A. Lippman-Hand. (1983). *If Nothing Goes Wrong, Is Everything All Right? Interpreting Zero Numerators*. JAMA 249(13), pp. 1743–1745. DOI 10.1001/jama.1983.03330370053031。 [来源](https://cdn.jamanetwork.com/article-minimal/385438)。核查级别/定位：零事件独立二项界的例证，非摄影数据。

<a id="ref-r30"></a>

- **R30** [R] X. Liang, L. Jiang, M. Qiao, Y. Guo, Y. Zhang, X. Deng, S. Li, Y. Liu, M. Xu. (2026). *Burst Image Quality Assessment: A New Benchmark and Unified Framework for Multiple Downstream Tasks*. Proceedings of the AAAI Conference on Artificial Intelligence 40(9), pp. 6880–6888. DOI 10.1609/AAAI.V40I9.37621。 [会议原文](https://ojs.aaai.org/index.php/AAAI/article/download/37621/41583#page=1)。核查级别/定位：公开会议原文派生集分析（pp. 6881–6882 / PDF 第3页）；单帧与多帧下游目标不同、来源集重构非独立。

<a id="ref-s01"></a>

- **S01a** [N] International Organization for Standardization (ISO). *ISO 12233:2024 — Digital cameras — Resolution and spatial frequency responses*. 第 5 版。 [ISO 12233:2024](https://www.iso.org/standard/88626.html)。核查级别/定位：官方标准目录及摘要，不声称读取完整条款。
- **S01b** [N] ISO. *ISO 12233:2024/Amd 1 — Digital cameras — Resolution and spatial frequency responses — Amendment 1*. [Amd 1 项目页](https://www.iso.org/standard/93629.html)。核查级别/定位：项目页，核查时 under publication，未作生效标准。

<a id="ref-s02"></a>

- **S02** [N] ISO. *ISO 20954-1:2026 — Digital imaging — Measurement method for image stabilization performance — Part 1: Optical systems*. 第 2 版。 [ISO 20954-1:2026](https://www.iso.org/standard/91285.html)。核查级别/定位：现行官方目录/摘要。

<a id="ref-s03"></a>

- **S03** [N] ISO. *ISO 15739:2023 — Photography — Electronic still-picture imaging — Noise measurements*. 第 4 版。 [ISO 15739:2023](https://www.iso.org/standard/82233.html)。核查级别/定位：现行官方目录/摘要。

<a id="ref-s04"></a>

- **S04** [N] ISO. *ISO 17321-1:2012 — Graphic technology and photography — Colour characterisation of digital still cameras (DSCs) — Part 1: Stimuli, metrology and test procedures*. [ISO 17321-1:2012](https://www.iso.org/standard/56537.html)。核查级别/定位：官方目录/摘要，2022 复审确认。

<a id="ref-s05"></a>

- **S05** [N] ISO / International Commission on Illumination (CIE). *ISO/CIE 11664-6:2022 — Colorimetry — Part 6: CIEDE2000 colour-difference formula*. [ISO/CIE 11664-6:2022](https://www.iso.org/standard/82662.html)。核查级别/定位：官方目录/摘要；适用物体色。

<a id="ref-s06"></a>

- **S06** [N] International Color Consortium (ICC). *ICC.1:2022 Image technology colour management — Architecture, profile format, and data structure*. v4.4。 [International Color Consortium · ICC Specifications](https://www.color.org/icc_specs2/)。核查级别/定位：ICC 官方规范目录；仅配置文件及色彩链适用范围。

<a id="ref-s07"></a>

- **S07** [N] ISO / International Electrotechnical Commission (IEC). *ISO/IEC 29170-3:2026 — Information technology — JPEG AIC Assessment of image coding — Part 3: Subjective quality assessment of high-fidelity images*. [ISO/IEC 29170-3:2026](https://www.iso.org/standard/90208.html)。核查级别/定位：官方目录/摘要。

<a id="ref-s08"></a>

- **S08a** [N] ISO. *ISO 17850:2015 — Photography — Digital cameras — Geometric distortion (GD) measurements*. [ISO 17850:2015](https://www.iso.org/standard/60819.html)。核查级别/定位：现行目录待修订；摘要。
- **S08b** [N] ISO. *Revision project for ISO 17850 — Digital imaging — Geometric distortion (GD) measurements*. 2026 项目。 [修订项目](https://www.iso.org/standard/93631.html)。核查级别/定位：2026 核查不同抓取页呈 CD/DIS 状态不一致；未视为已发布替代。

<a id="ref-s09"></a>

- **S09** [P] Adobe. *How to specify import options in Lightroom Classic*. 在线帮助。 [Adobe · Lightroom Classic: import options / previews](https://helpx.adobe.com/lightroom-classic/desktop/import-photos/photo-video-import-options.html)。核查级别/定位：厂商官方说明；内嵌/生成预览，网页更新随版本。

<a id="ref-s10"></a>

- **S10** [N] ISO. *ISO 19084:2015 — Photography — Digital cameras — Chromatic displacement measurements*. [ISO 19084:2015](https://www.iso.org/standard/63894.html)。核查级别/定位：官方目录/摘要。

<a id="ref-s11"></a>

- **S11** [N] ISO. *ISO 20462-1:2005 — Photography — Psychophysical experimental methods for estimating image quality — Part 1: Overview of psychophysical elements*. 第 1 版。 [ISO 20462-1:2005](https://www.iso.org/standard/38330.html)。核查级别/定位：官方目录/摘要，2025 复审确认。

<a id="ref-s12"></a>

- **S12** [N] Federal Agencies Digital Guidelines Initiative (FADGI). *Technical Guidelines for Digitizing Cultural Heritage Materials*. 第 3 版，2023。 [FADGI · Technical Guidelines for Digitizing Cultural Heritage Materials](https://www.digitizationguidelines.gov/guidelines/digitize-technical.html)。核查级别/定位：官方数字化作业指南，不作普通照片评分。

<a id="ref-s13"></a>

- **S13a** [M] Joint Committee for Guides in Metrology (JCGM). *Evaluation of measurement data — The role of measurement uncertainty in conformity assessment*. JCGM 106:2012. BIPM. DOI 10.59161/JCGM106-2012。 [来源](https://www.bipm.org/en/doi/10.59161/JCGM106-2012)。核查级别/定位：公开文件；指定规格及测量不确定度的符合性判断。
- **S13b** [M] JCGM. *Guide to the expression of uncertainty in measurement — Part 6: Developing and using measurement models*. JCGM GUM-6:2020. BIPM. DOI 10.59161/JCGMGUM-6-2020。 [来源](https://www.bipm.org/en/doi/10.59161/JCGMGUM-6-2020)。核查级别/定位：公开指南；测量模型，非摄影打分。

<a id="ref-s14"></a>

- **S14a** [N] ISO. *ISO 14524:2009 — Photography — Electronic still-picture cameras — Methods for measuring opto-electronic conversion functions (OECFs)*. 第2版；2020确认，待修订。 [来源](https://www.iso.org/standard/43527.html)。核查级别/定位：目录摘要；测量输入曝光及输出响应，不用于单张推断。
- **S14b** [N] ISO. *Revision project for ISO 14524*, 第3版 DIS 项目。2026-11-13 40.00。 [来源](https://www.iso.org/standard/93795.html)。核查级别/定位：项目非已发布替代。

<a id="ref-s15"></a>

- **S15a** [N] ISO. *ISO/TS 19567-1:2016 — Photography — Digital cameras — Texture reproduction measurements — Part 1: Frequency characteristics measurements using cyclic pattern*. [来源](https://www.iso.org/standard/65356.html)。核查级别/定位：目录/摘要；2025确认，周期纹理靶；质量容许范围非本文件给定。
- **S15b** [N] ISO. *ISO/TS 19567-2:2019 — Photography — Digital cameras — Part 2: Texture analysis using stochastic pattern*. [来源](https://www.iso.org/standard/70955.html)。核查级别/定位：目录/摘要；2025确认，随机纹理靶，主客观可不一致。

<a id="ref-s16"></a>

- **S16a** [P] Adobe Inc. *Digital Negative (DNG) Specification*, Version 1.7.1.0, September 2023. §§/PDF pp. 15, 27–29, 98–99。 [来源](https://helpx.adobe.com/camera-raw/desktop/dng-and-file-formats/digital-negative.html)。核查级别/定位：厂商公开格式规范；proxy、线性化、黑白位；2026 SDK日期不等于规范新版。
- **S16b** [P] LibRaw. *LibRaw API: Data Structures and Constants — libraw_colordata_t*. 在线文档，日期未标。 [来源](https://www.libraw.org/docs/API-datastruct.html)。核查级别/定位：解码器字段说明；data_maximum、maximum、linear_max 不等同独立标定。

<a id="ref-s17"></a>

- **S17** [N] ISO. *ISO 22028-1:2016 — Photography and graphic technology — Extended colour encodings for digital image storage, manipulation and interchange — Part 1: Architecture and requirements*. 第2版，2026确认。 [来源](https://www.iso.org/standard/68761.html)。核查级别/定位：目录/摘要；图像状态，不规定任意应用的处理链。

<a id="ref-s18"></a>

- **S18** [N] ISO. *ISO 12232:2019 — Photography — Digital still cameras — Determination of exposure index, ISO speed ratings, standard output sensitivity, and recommended exposure index*. 第3版，含 Amd 1:2020；2024确认。 [来源](https://www.iso.org/standard/73758.html)。核查级别/定位：官方目录；相机感光度及曝光指数，不是单张质量诊断。

<a id="ref-s19"></a>

- **S19a** [N] ISO. *ISO 20462-2:2005 — Photography — Psychophysical experimental methods for estimating image quality — Part 2: Triplet comparison method*. 第1版，2025确认；已发布技术勘误 ISO 20462-2:2005/Cor 1:2007（[官方勘误目录](https://www.iso.org/standard/45565.html)）。 [来源](https://www.iso.org/standard/38332.html)。核查级别/定位：目录/摘要；实验三联比较，不能把序数当JND。
- **S19b** [N] ISO. *ISO 20462-3:2012 — Photography — Psychophysical experimental methods for estimating image quality — Part 3: Quality ruler method*. 第2版，2022确认。 [来源](https://www.iso.org/standard/54617.html)。核查级别/定位：目录/摘要；质量标尺实验语境，非本评分器认证。

<a id="ref-s20"></a>

- **S20a** [N] ISO. *ISO 3664:2025 — Graphic technology and photography — Viewing conditions*. 第4版。 [来源](https://www.iso.org/standard/83759.html)。核查级别/定位：目录/摘要；反射/透射物观看，不适用屏幕软打样。
- **S20b** [N] ISO. *ISO 12646:2015 — Graphic technology — Displays for colour proofing — Characteristics*. 第3版，2022确认。 [来源](https://www.iso.org/standard/57311.html)。核查级别/定位：目录/摘要；色彩打样显示条件，不是任意屏幕。
