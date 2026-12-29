# FrameSift 照片评价基准：什么值得留

**文档版：1.1.2 · 研究提案 · 2026-12-30（悉尼）**。文档版与程序版本无关。程序从 1.1.2 起按本基准工作，接入范围见 [§7](#integration)；量尺自文档版 1.1.0 起未变，程序里标注的基准版本仍是 1.1.0。本基准没有经过盲评，也没有在用户照片上校准。适用：离线挑片、同组取舍、人工复核及组照编辑。姐妹文档：[照片技术评分基准](PHOTO_TECHNICAL_BENCHMARK.md)。旧版[六维试行表](PHOTO_JUDGING_STANDARD.md)及[人工评分卡](PHOTO_SCORECARD.html)保留。

## 1. 决策顺序：先问留来做什么，再看哪张好

1. **定任务和交付。** 写一句「为谁、要看/传达什么、在哪看」。记录单张、连拍还是组照；指定画幅、尺寸、文字说明、必须出现的人/物或关键瞬间。标明意图来源：作者明示、编辑约定、观察推测、未知；不要把猜测当成任务。没有任务时先描述、给候选，不判失败。
2. **先描述再解释。** 在适配窗口看全图，把「右侧两个人同时望向门口」这种可指出的位置与关系，和「像在等人」这种解释分别写。再描述一个合理的替代解读。全图看完才放大复查。若任务含真实标题/图注，记录一次无文字初读与一次在合法且真实文字条件下的判断（非所有任务都要做两轮）；未知作者意图不补造标题或图注 [R26]。此方法借鉴 Getty [A01]；评分并非 Getty 制定。
3. **选比较单位。** 单张按约定用途判断；连拍只比相同事件/视角的可比机位；组照看不同照片怎样共同构成叙事，而非每个瞬间只留冠军。若任务是在 HDR、降噪、超分辨率或其他多帧合成中保留输入，比较单位变为互补帧组，不按单帧美学淘汰（曝光或清晰不足的帧可能有所贡献）[R30]。家庭档案等私人意义由用户说明；得不到说明就保留可能重要的候选。
4. **按轴给人工判断。** 记录分数或状态、看见的证据、区域/观看尺度、置信度。依[技术基准](PHOTO_TECHNICAL_BENCHMARK.md)另记可见损失。叙事与技术可以相反；同一独立观察使用同一 observation_id 并跨轴引用；不能把同一处剪切、拖影等再变成数次扣分。
5. **给可撤销结论。** 用「首选」「并列保留」「补充帧」「待复核」，附一句相比哪张、为什么。评分与活动参赛资格分开；没有任何低分触发删除、覆盖用户标星、移动原片或自动投稿。

## 2. 共同量尺：0–4 是有序人工锚点，不是百分制

|状态|含义与使用门槛|
|---|---|
|0 未达成|已知该轴适用，且能指出哪个必要目标在此帧无法达成；不是“不喜欢”。|
|1 明显受阻|目标仍有迹可循，但依赖超出约定交付条件的猜测、放大或旁白，才能弥补本应可读的主要信息。约定文字可构成作品，交付尺寸内的合理放大本身不降分。|
|2 部分达成|主要信息可读，但有具体干扰、歧义或缺少关系；可做替补或说明性画面。|
|3 达成|在承诺的交付条件下清楚实现该轴任务，不因简洁、朴素、居中或常见手法而降分。|
|4 增益|不仅达成，还能指明某一选择怎样增加意义、层次、节奏或可读性；不等于更艳、更满、更难拍。|
|unknown / N/A|适用但依据不足（如不了解纪念意义）/ 此任务不问该轴（如静物目录不要求瞬间）；均留空，不填 0 或中位数。|

每轴输出对象建议为 `{id, state, grade?, observation_id, cue, region_or_relation, alternative, confidence, evaluator}`。state 取 `scored/unknown/not_applicable`，只有 scored 才有 grade。confidence 分 high/medium/low，指证据与任务能否支持该判断，不是模型概率。证据可写「全图，人物前臂与道具在轮廓线上相接」；不要只写“高级”或“构图不好”。关键条件不明先询问/复核，勿假设意图。

### 五个维度（均为 FrameSift 提案）

|ID｜评什么|0 / 1|2|3 / 4|依据或反例|
|---|---|---|---|---|
|E1 INTENT_CONTENT｜意图、信息或感受可否被读到|0 已知要求的事件/对象完全不可辨；1 必须借助超出任务约定的图注或观看条件才勉强猜出必要关系|对象可辨，但主要信息与别的解读竞争|3 能读到约定的内容或非具象感受；4 某细节或并置增加第二层有根据的理解|A01、A07、C02|
|E2 FRAME_RELATIONS｜取景、边界、空间与视线路径|0 取景切走任务必须交代的关系；1 关键轮廓被混淆|主体可认，边缘或重叠干扰必要关系|3 布局适合意图；4 可指出间隙、重叠、留白、层次或重复如何组织读序|A02–A06、A10|
|E3 LIGHT_MATERIAL｜光、明暗、色彩或无彩与材质|0 在任务交付下调性掩盖必要线索；1 线索只有局部可见|可读但明暗/色彩对任务的支持不稳定|3 层次和材质实现意图；4 同一选择增加情绪或视觉关系，且能指向具体部位|A02、A03、A05、A08；技术性损失另记 T3–T5|
|E4 MOMENT_RELATION｜时机、表情、姿态或事件关系|0 必须发生的接触/动作用途缺失；1 可见参与者却很难判定动作关系|动作/关系可认但最有区分性的手势或呼应部分遮挡|3 捕捉到所需动作或静止姿态；4 一处短暂呼应使多个要素意义相连|A06、C02、C04；没有时刻任务可 N/A|
|E5 SERIES_CONTRIBUTION｜只问某图对已定义组照的贡献|0 所选帧与说明或叙事目标直接抵触；1 新增价值仅依赖猜测|补背景、节奏或覆盖，亦有明显可替代段落|3 承担可说清的角色；4 重复/对照/转折改变相邻图的阅读，拿掉就损失可指的关系|A04、A09、C03、C05；单张/普通连拍默认 N/A|

**解释冲突示例：** 右上角有醒目的红色招牌。在证件/商品识别任务中，它可能遮挡轮廓（E2=2）；在街头画面中，它可能与手势、另一处红色建立清楚读序（E2=4）。应记录关系，而非“有亮色就扣”。一幅剪影若讲的是两人交接，交接轮廓清楚即可 E1=3；若任务是核验面部身份，同一张可能 E1=0。分数属于任务，不属于像素。

## 3. 按场景改变问题，而不是替换成固定权重

|用途 / 方法|先看什么|不要当成失败；何时转人工|
|---|---|---|
|人像、舞台、角色扮演或合影|主体约定、神态、姿态、手与道具、人与人的观看关系|低调、深肤色、闭眼、背影、遮脸并非缺陷；只有明确“全员正面睁眼”才检查该条件。不要做人种、身份、吸引力推断。A05|
|纪实、街头、新闻或活动|谁与什么发生了关系，前后景是否给出必要环境；图注与现场来源另核|多层画面可以有多条读序；新闻真实性需原始材料，不能由画风或像素评分证明。A03、C02|
|体育与舞台动作 / 人物专题|动作阶段、轨迹方向、身体和器械关系；问是冻结姿态还是表现速度；区分动作/即时反应与场外人物、肖像专题（C09）|追焦横移时背景拖影可成立；跳水入水帧和腾空帧各负不同任务，不强行选唯一赢家。A06、A12、C04|
|航空、交通与载具|识别记录看整机、外形和规定的标志；运动表达看姿态、路径、轮廓与背景；编队或环境叙事看多个对象与空间的关系。|不要把桨叶拖影、主体偏侧、背景拉丝当然视为失败；是否需要全机入镜取决于任务。A12、A13|
|野生动物与生态|行为记录看可辨的特征与互动；环境肖像看尺度、栖息地关系|主体小、眼不突出、背景有运动不是失败；引扰、摆拍或合成是否获准交给适用赛事/人审。A06、C01|
|风景、低照度、天文|层次、光、尺度和时间；先定义云、水或星体是点还是轨迹|中心地平线、雾、留白、长曝、星轨可以是组织方法。测量用途另核基准与精度。A02、A10|
|建筑、室内与类型学|结构、立面、物与空间、重复与尺度；若任务是档案正视图才查指定视面|透视收敛、正面居中或重复并非过错；跨作品重复可以驱动比较。A04|
|微距、科学新闻与研究图版|目标结构与焦平面；测量任务另问尺度尺/成像条件|浅景深可以孤立结构；科学新闻评价信息与关系，研究图版依明确版次政策核原件、处理披露及尺度；不用“漂亮”替代真实性 [C09、C10]。Blossfeldt 的植物局部放大是艺术例而非科学定量证据 [A14]。|
|商品、目录与创意静物|目录验约定的面、标志、包装与交付；创意静物看材质、布光和关系|指定主图可要求固定角度/背景；艺术静物不照搬白底要求。印相工艺也可改变表现。A08、C06|
|抽象、拼贴、另类工艺|看形、节奏、肌理、光印及工艺；记录已知方法，不反推器材|不要求单一主体、镜头、EXIF、写实颜色或水平线；多负片在艺术任务可成立，在新闻场景另核。A07、A10|
|组照、私人纪念与叙事|开场/交代/转折/收束、重复是否有新意义；必留人物或片刻由用户指定|说明文字和重复可构成作品；不把最锐的多张近重复当作完整叙事。A09、C03、C05|

**构图反例速查：** 中央地平线 ↔ 非对称；留白 ↔ 密集多层；全景小主体 ↔ 局部特写；斜线裁切 ↔ 端正完整；清晰冻结 ↔ 有指向的拖影；彩色呼应 ↔ 以灰阶塑形。每一对都要回答「这个选择帮人看见了什么」；不自动奖励三分线、黄金比例、面部面积、无噪、强虚化、高饱和或符合某一文化视线习惯。SFMOMA 的 Provoke 及实验影集反例 [A11] 说明粗粒/模糊/脱焦和强烈裁切有时承载意图；在特定风景实验中位置确实影响判断，在跨作品研究中又不普遍对应较高审美评价 [R05]。草率把它们做成一个通用权重会把成功反例判错。

## 4. 同一事件有多张时怎样挑

- 先核实分组，排除合并错的跨场景片；若完整动作被分成两组则允许跨组复查。第一轮找**不可替代/必留事件集合**；第二轮仅在相同功能的候选间做 A 胜、B 胜、平局或不可比。相邻快门可能互补。研究只支持在照片组内找偏好/代表帧 [R01、R02]，不支持“时间第一张”“最锐一张”或一个模型分数适用于任何人。
- 每对记录决定性关系、相反证据和适用尺度；低置信、特征缺失、两帧难分或用户标为保护的，保留多帧。例：甲可读传球接触但面部稍软；乙脸更锐，球已飞出边界。体育报道若约定“交接瞬间”，保甲且可保乙作人物特写；宣传头像若约定看脸，可反选。不得由技术差 1 档否定不可替代瞬间。
- 组照另建顺序，在每张旁记角色（定位、桥接、冲突、停顿、收束等）以及拿掉后的影响。例：同一厨房桌面反复出现可能让人物关系的变化可读 [A09]；这不是连拍去重失败。输出可为多个等价序列。
- **不设跨题材通用权重或合格线。** 默认给维度向量、证据和成对决定，不给总分。0–4 是序数：仅支持同一轴/同一任务的等级顺序，不能假定相邻档等距、各轴可相加或以均值/MSE 验证。按任务预声明重要轴；仅当二者可比、重要轴均已知、都非唯一必留例外，且 A 在所有重要轴不差、至少有一严格更好时，给 A 优于 B 的无权 Pareto 提示（提案，不是统计或人审胜负）。指标互有优劣即保留；配对结果成环或图不连通即保留候选，不强制全排序。不可比、真平局与评审分歧分别记录。见[技术量尺方法 R21/R22](PHOTO_TECHNICAL_BENCHMARK.md#ref-r21)。若特定团队需要排序，先在盲测中校准该用途的优先顺序，记录任务卡版本/覆盖/置信区间。不同任务、不同覆盖或关键项 unknown 的结果不相减、不排名。

### 一张可抄的人工审片单（虚构例，不涉及私人素材）

|字段|例|
|---|---|
|任务 / 比较单位 / 交付|环境野生肖像；同一机位 4 张连拍；短边 1200 px 屏幕|
|原始描述 / 意图来源|灰色鸟立在右侧，树枝和芦苇走向相反；编辑要求传达环境中的静与动|
|美学项|E1=3（位置可辨），E2=4（两条方向引向鸟），E3=3（灰阶能分开主体），E4=3（静止姿态成立），E5=N/A|
|竞争解释 / 技术证据|也可能是偶然拖影；比邻帧和目标尺寸，鸟冠轮廓仍可辨；T2 见姐妹文档，不把背景模糊重复扣 E2/E3|
|决策 / 置信|该意图下甲优于更锐但枝条压过鸟头的乙；叙事 medium，目标可辨 high。未知赛事限制则资格为 unknown，不影响私人留片。|

## 5. 赛事并非统一答案；资格有自己的轨道

|来源 / 适用对象|只借鉴什么|绝不拷贝成通用分|
|---|---|---|
|C01 · 英国自然历史博物馆，Wildlife Photographer of the Year，本次在线成人规则 §6(2)、§5(6–7)|野生题材兼看原创、叙事与伦理；特定处理和堆栈受条件限制|不把所有合成判坏；不知道拍摄史就记待核，不从画面推断摆拍/骚扰。|
|C02 · World Press Photo 2027，程序 §E 印刷页 8（PDF 第 9 页）与核验流程|视觉、故事及意义；整体获奖作品的代表性是评审制度目标；真实性另核|代表性不是按个人身份给单张打分；只凭预览不签发“真实”。|
|C03 · RPS Associate，2027 框架|看意图、一致性、摄影/技术/编辑/展示选择；六方面整体评估|属资格/作品集评核，并非逐项竞赛计分。|
|C04 · World Sports Photography Awards，2027 FAQ|体育动作中创意、技术、构图等一同看；具体任务决定冻结或动感|不创设百分比、不要求统一快门或全画面冻结。|
|C05 · Sony World Photography Awards 2027 Series|该类别 5–10 幅并附项目说明，系列有独立的判断单位|不是单张要求，更不是 FrameSift 连拍帧数限制。|
|C06 · GS1 Product Image Standard Release 5.1 §§1.2/1.4/1.5|商业交换有具体的图像类型、角度和规范，应先选适用产品/主视图|目录技术符合性不是艺术静物的好坏。|
|C07 · PPA IPC，2027 首轮|构图、影响力、风格、技术各最高 25 分，是该轮正式制度|不等于 PPA 另一套 Merit Image Review 的元素，更不是本工具权重。|

建议资格字段 `eligibility=not_applicable/unknown/review/confirmed_ineligible`，另存规则版和不符合的具体条款；已经核实符合的项目可在独立核查记录标 `verified_for_named_rule`，不要以无警告代替核验。私人挑片无参赛任务时 not_applicable；仅当明示比赛且证据足够才断言不合规。评审页会随新一届改写，参赛当日复查，不能把历史页当现行投稿承诺。

## 6. 来源账本：支持哪个判断，不支持什么

N 正式规范/规则（只约束其适用对象）；R 同行评议研究（效果只属其数据、任务、分析）；M 测量/统计方法（迁移需验证）；I 馆藏/策展/作品例（可反驳绝对规则而非验证权重）；P 专业教程、厂商技术说明（使用经验或产品语义）；D 作者数据说明/许可（不是独立结果）；H 本项目提案（未经验证、不借外部权威伪装成科学阈值）。来源类别不是一张照片的等级；同类内还要看是否直接、是否报告局限、是否可重复。

同组 ID 链到[正式参考书目](#references)；本节是快速索引，下面的命题账本明确它们实际支持与不支持什么。

以下条目均以主办方、馆藏、作者所属机构或正式论文为来源。访问核对：**2026-12-30 悉尼（UTC 12-29）**。日期可能指作品/论文/赛季/批准版本，不虚构网页更新日期；无日期的馆藏页仅用作可复核反例。作品图像版权归原权利人；本文没有复制图像或把它们当训练数据。

|ID|官方来源、版本或日期|用途 / 边界|
|---|---|---|
|[A01](#ref-a01)|[J. Paul Getty Museum · Exploring Photographs / Ways of Seeing](https://www.getty.edu/education/for_teachers/curricula/exploring_photographs/background1.html)，教材页，未列页期|描述、形式分析、解释分层；不是打分表。|
|[A02](#ref-a02)|[Singapore Art Museum · Hiroshi Sugimoto: Form Is Emptiness](https://www.singaporeartmuseum.sg/art-events/exhibitions/hiroshi-sugimoto)，展期 2026-05-29 至 10-11，已结束|海天界线与长曝光：居中、极简与时间；后设反例，不规定所有风景。|
|[A03](#ref-a03)|[Magnum Photos · Alex Webb: The Suffering of Light](https://www.magnumphotos.com/arts-culture/alex-webb-the-suffering-of-light/)，作者作品专题，未列页期|色彩、多层、拥挤关系；不是街头照必须复杂。|
|[A04](#ref-a04)|[The Met · Bernd & Hilla Becher](https://www.metmuseum.org/exhibitions/becher)，展期 2022-07-15 至 11-06|工业建筑类型学与并列：同一方法反复使用可供比较。|
|[A05](#ref-a05)|[Princeton University Art Museum · Muholi, Somnyama I, Paris](https://artmuseum.princeton.edu/art/collections/objects/138542)，作品 2014，馆号 2021-226|深黑调与自我表现；不可按统一“理想肤色亮度”判断。|
|[A06](#ref-a06)|[Natural History Museum · Grey Heron Evening](https://www.nhm.ac.uk/wpy/gallery/2026-grey-heron-evening)，2026，15–17 岁组 Highly Commended，不是冠军|环境拖影与鸟的可辨特征同存；获认可个例，不是所有模糊都成功。|
|[A07](#ref-a07)|[MoMA · Man Ray, Rayograph](https://www.moma.org/collection/works/44658)，作品 1923|无镜头工艺；不能要求焦点、相机 EXIF 或写实主体。|
|[A08](#ref-a08)|[Irving Penn Foundation · A note on print types](https://irvingpenn.org/news/2017/3/22/a-note-on-print-types)，Alex Dennett，2017-04-14|输出工艺影响表现；不是目录商品交付规范。|
|[A09](#ref-a09)|[National Gallery of Art · Carrie Mae Weems and the Kitchen Table](https://www.nga.gov/stories/articles/carrie-mae-weems-everyday-experiences-black-women-kitchen-table)，Katy Hessel，2023-02-23，讨论 1990 年作品|重复陈设、相邻图与文字构成阅读；不等于组内冗余。|
|[A10](#ref-a10)|[国立历史博物馆 ·《潛江曉汲》](https://collections.culture.tw/nmh_collectionsweb/Collection?GID=MQMWMFMXM4)，馆号 87-00262，1998 为捐赠年|多负片与空间留白；是创作个例，不能套作新闻规则。|
|[A11](#ref-a11)|[SFMOMA · Focus on Japanese Photography](https://www.sfmoma.org/publication/focus-japanese-photography/)，项目导言 2017-11；具体条目日期可能不同|Provoke 的粗粒、模糊、脱焦及 Farewell Photography 的强烈裁切是审慎反例，不能把缺陷词当结论。|
|[A12](#ref-a12)|[Nikon · Dave Black: 10 Tips for Better Camera Panning](https://www.nikonusa.com/learn-and-explore/c/tips-and-techniques/10-tips-for-better-camera-panning)，专业摄影教学，未列页期|主体与背景有不同运动表达；不是相机性能计量，也不规定统一快门。|
|[A13](#ref-a13)|[Nikon · Moose Peterson: Taking Great Photographs at Airshows](https://www.nikonusa.com/learn-and-explore/c/tips-and-techniques/taking-great-photographs-at-airshows)，专业摄影教学，未列页期|示范有意保留螺旋桨拖影；只说明摄影方法，不照搬设备快门设定。|
|[A14](#ref-a14)|[MoMA · Karl Blossfeldt](https://www.moma.org/artists/24413-karl-blossfeldt)，馆藏艺术家页，列作品日期（非网页日期）|植物局部、放大与结构的艺术表现；非科学尺度测量。|
|[C01](#ref-c01)|[NHM · Adult competition rules](https://www.nhm.ac.uk/wildlife-photographer-of-the-year/competition/rules.html)，2027（第63届）在线规则，§5、§6，参赛时复查|伦理、原创/叙事、处理资格。|
|[C02](#ref-c02)|World Press Photo：[2027 Contest – Judging Procedures §E（印刷 p.8 / PDF 第 9 页）](https://www.worldpressphoto.org/getmedia/c8b89379-ddd1-45cb-ae2f-21985c21cc74/2027-Contest-Judging-Procedures.pdf#page=9)；[原始图核验流程](https://www.worldpressphoto.org/contest/verification-process/how-is-manipulation-detected)|视觉/故事与获奖整体代表性；原件核对与像素打分分轨。|
|[C03](#ref-c03)|[Royal Photographic Society · Associate](https://rps.org/qualifications/associate/)，2027 评估框架，在线资格页|有目的且连贯的一组作品；非逐图逐项分数。|
|[C04](#ref-c04)|[World Sports Photography Awards · FAQs](https://worldsportsphotographyawards.com/footer/faqs)，2027 届页面|体育摄影的多维判断，非冻结标准。|
|[C05](#ref-c05)|[World Photography Organisation · Sony World Photography Awards Series](https://www.worldphoto.org/sony-world-photography-awards/series)，2027 赛季|系列数量属于本届赛制；不可推至连拍或单张。|
|[C06](#ref-c06)|[GS1 · Product Image Standard](https://ref.gs1.org/standards/product-image-specification/)，Release 5.1.0，2026-09 批准，2026-10-19固定版发布，§1.2、1.4、1.5|用于商品影像信息交换；不是通用美学。|
|[C07](#ref-c07)|[Professional Photographers of America · IPC Resources](https://www.ppa.com/events/photo-competitions/ipc-resources)，2027 IPC 首轮|明确四项各 25；不借用其比例。|
|[R01](#ref-r01)|[Chang 等 · Automatic Triage for a Photo Series](https://collaborate.princeton.edu/en/publications/automatic-triage-for-a-photo-series/)，ACM TOG / SIGGRAPH，2016，DOI 10.1145/2897824.2925908（[作者项目页](https://pixl.cs.princeton.edu/pubs/Chang_2016_ATF/index.php)；[作者预印本](https://gfx.cs.princeton.edu/gfx/pubs/Chang_2016_ATF/chang2016-triage-preprint.pdf#page=1) 为备用入口）|挑系列中的代表帧；不能推出普遍审美权重。|
|[R02](#ref-r02)|[Wang 等 · Real-Time Burst Photo Selection](https://www.microsoft.com/en-us/research/publication/real-time-burst-photo-selection-using-a-light-head-adversarial-network/)，IEEE TIP 卷 29|机器挑出的单张可与人选第一/前三比较；研究数值不是本项目实测或发布门槛。|
|[R03](#ref-r03)|[Yang 等 · Personalized Image Aesthetics Assessment With Rich Attributes](https://openaccess.thecvf.com/content/CVPR2022/papers/Yang_Personalized_Image_Aesthetics_Assessment_With_Rich_Attributes_CVPR_2022_paper.pdf)，CVPR 2022；[Vessel 等 · Stronger shared taste…](https://pubmed.ncbi.nlm.nih.gov/29936343/)，Cognition 2018|个体偏好与不同内容域的观察者一致性有差异；不推断某位用户的偏好。|
|[R04](#ref-r04)|[Kong 等 · Photo Aesthetics Ranking Network with Attributes and Content Adaptation](https://vision.ics.uci.edu/papers/photo-aesthetics-ranking-network-with-attributes-and-content-2016/)，ECCV 2016；[作者发布说明](https://github.com/aimerykong/deepImageAestheticsAnalysis)|属性和排序可做对照；数据限研究用途，不能自动随产品分发/训练商用模型。|
|[R05](#ref-r05)|[Svobodova 等 · Does the composition of landscape photographs affect visual preferences?](https://www.sciencedirect.com/science/article/abs/pii/S0272494414000085)，Journal of Environmental Psychology，2014；[Amirshahi 等 · Evaluating the Rule of Thirds in Photographs and Paintings](https://doi.org/10.1163/22134913-00002024)，Art & Perception，2014（[作者机构全文](https://www.uniklinikum-jena.de/anatomie1_media/Inhalte/AmirshahiARTP2014-font-14.pdf#page=1)）|对照范围不同的研究；构图位置可能影响观看，不是“离三分线越近越好”的统一函数。|
|[A15](#ref-a15)|A15 · I（见参考书目）|E2、E5：何藩的强裁切与组织场景实例；艺术创作手法不能移为新闻许可。|
|[A16](#ref-a16)|A16 · I（见参考书目）|E1/E5：档案原件必须结合来源和系列，不能从名作像素还原当事人心理。|
|[C08](#ref-c08)|C08 · N（见参考书目）|航空评审及当届图像处理区别；规则不等于任意航空图的技术分。|
|[C09](#ref-c09)|C09a · N（见参考书目）；C09b · N（见参考书目）；C09c · N（见参考书目）|新闻任务不同赛类、首轮整体分、决赛讨论；原件、现场和许可独立于技术美学。|
|[C10](#ref-c10)|C10a · N（见参考书目）；C10b · N（见参考书目）|科学摄影参赛限制与期刊图像完整性存在任务差异；非普通照片色彩规则。|
|[C11](#ref-c11)|C11 · N（见参考书目）|同一广告系列的功能整体评审，非排版质量，当前届审查形式。|
|[C12](#ref-c12)|C12 · N（见参考书目）|项目语境、图文、组照及文件单位不同；非自动像素分。|
|[C13](#ref-c13)|C13 · N（见参考书目）|Sony 单张 Creative 的允许手法、前获奖限制与其他赛制不同。|
|[R06](#ref-r06)|R06a · R（见参考书目）；R06b · R（见参考书目）|E1/E2/E4：注视、意义和低层信息不能等同审美；意义图解释存在争议。|
|[R07](#ref-r07)|R07a · R（见参考书目）；R07b · R（见参考书目）|E2：观察性平衡规律与干预结果不同；摆放任务和评图偏好有区别。|
|[R08](#ref-r08)|R08a · R（见参考书目）；R08b · R（见参考书目）|E2/E4：真实照片变体盲评与极简/密集的视觉过程，反对默认原作胜或简单胜。|
|[R09](#ref-r09)|R09a · R（见参考书目）；R09b · R（见参考书目）|E1/E2/E4：关系知觉、图底组织和任务理解；解释不是逐项因果证明。|
|[R10](#ref-r10)|R10a · R（见参考书目）；R10b · R（见参考书目）|全轴：文字评语的可审计性、审美与技术评分不同，保留分歧。|
|[R24](#ref-r24)|R24a · R（见参考书目）；R24b · R（见参考书目）|E3：对比与饱和的条件性偏好，不将情绪、皮肤或参数量强行评分。|
|[R25](#ref-r25)|R25a · R（见参考书目）；R25b · R（见参考书目）|E2：文化研究相互参照但不可推断个人偏好；相似任务存在不一致。|
|[R26](#ref-r26)|R26 · R（见参考书目）|E1/E5：真实概念标题与无标题的观察任务不同。|
|[R30](#ref-r30)|R30 · R（见参考书目）|E4/E5、T1–T7：单帧挑片与多帧合成输入的目标及数据集重用不同。|

<a id="integration"></a>
## 7. 迁移、验收和维护

- 旧 A（清晰/运动）主要移至技术 T1/T2，B（光色与成像）拆成 E3 与 T3–T6，C（主体完整性）仅在用途要求时进入 E1/E2，D→E2，E→E4，F→E1/E3，E5 新增组照上下文。旧通用权重、85/70/50 优先门槛与五分近似差是试行值，不是自然常数或赛事标准。尤其旧量尺 2=完成基本要求、3=处理得好且强化主题；新量尺 2=部分达成、3=达成。旧分数与新分数不等值：保留旧记录及其原量尺版本，不直接按同分映射或加一升级；只能依据原始证据按新任务和新锚点重评。
- **程序接入情况（1.1.2）：** [judging.py](src/framesift/judging.py) 已按 E1–E5、T1–T7 逐项记录人工 0–4 档，未知保持未知，不再用中性值 2 填估分，也不给总分。程序只给线索，不评档。选定用途并评完重要轴后，同组照片按 §4 的无权 Pareto 规则给出「首选」「并列保留」「补充帧」「待复核」，不改动标记、星级和原片。旧 A–F 档照原样显示，不换算。
- **量化显示（1.1.2 之后的开发版）：** 只用不要求等距的数字：重要轴中评为 3 或 4 的项数（未评完时只报已评项数）、同用途同组的胜／负／持平张数，以及各轴代理测量值与同组中位或名次。不求和、不加权、不折算百分制，不跨用途比较；测量值不映射为档位。
- **尚未接入：** 参赛资格记录；每轴的文字证据、区域、观看尺度和置信度；多人盲评与校准。各用途的重要轴是本项目提案，未经校准。[composition.py](src/framesift/composition.py) 是描述线索，不是权威审美分类。[旧人工卡](PHOTO_SCORECARD.html)仍用旧量尺。本文件不定义新的 GUI 控件、CLI 命令或图像处理动作。
- 验收设计：按不同题材/工艺和反例对（居中/偏心、密集/极简、冻结/拖影、低/高调、彩色/黑白）抽样；在相同交付条件下，记录有经验者、任务编辑与用户的独立原始判断。困难或观点不同的对保留分布，不取多数后销毁异议。完整划分、盲评、基线和指标见[技术基准 §6](PHOTO_TECHNICAL_BENCHMARK.md#validation)。未做本地人审，不能宣称比旧法有效。
- **更新判据：** 新来源必须能定位发布主体、版本/日期和支持的窄命题；影响现有锚点时优先找第二个独立来源与反例。赛事按届替换、馆藏材料按作品保留，考察新研究是否真正跨设备/题材重现，不能因为页面更“新”就推翻旧作品。链接失效标“待核”，不能拿搜索摘要替代规则。记录“旧规则 → 新规则、理由、影响、是否须重标”，改分界或排序政策需升主版并重做分层盲测。
- **版本记录：**
  - 1.1.2 / 2026-12-30：说明更新。补记程序的量化显示及其边界；量尺、锚点和排序规则未改，已有评分不须重评。
  - 1.1.1 / 2026-12-30：说明勘误。更新程序接入情况，替换“没有接入程序”等过时说明；量尺、锚点、排序规则和引文未改，已有评分不须重评。
  - 1.1.0 / 2026-12-30：二轮深入核验及正式书目；区分视觉注意/关系/偏好，补同图变体实证、目标与序数量尺验证、不同赛制/科学图版边界、多帧合成保留任务。无评分器实现或真实片库校准。最终独立只读验收（2026-12-30）无阻断问题；修正 EA04 的分轨表述，避免把表达和技术评价误述成统计独立。
  - 1.0.1 / 2026-12-30：经独立证据与一致性复核，收窄日本摄影个案表述，明确文字与正当观看条件、旧分数迁移限制及跨轴观察 ID；纠正 WPP 页号，增加航空/交通与植物局部实例，补论文机构入口。本次仅澄清提案和修正引文，不声称校准完成。
  - 1.0.0 / 2026-12-30：首次拆出美学、技术、资格、组照和用户保护；未设统一总分、未运行评分器。
- **持续维护：** 建议定期（月度）复查；遇到赛事换届、标准正式修订或新跨域外测提前复核。仅链接/引文或说明勘误升补丁版；新增独立适用域升小版，改核心锚点或排序升主版并留旧记录。优先研究未验证用途，不为凑数量追加转载。

## 8. 第二轮命题验证账本：证据能推到哪一步

### 8.1 把构图和审美的假设拆开检验

|命题、适用轴|证据及冲突（不可用“通过/失败”替代）|项目约束、可证伪测试（未执行）|
|---|---|---|
|EA01：注视 ≠ 任务重要性 ≠ 关系可读 ≠ 美感，E1/E2/E4|[R06](#ref-r06)：2017 意义图在场景注视预测中的表现，2024 对照发现图中也包含低层信息，场景熵提供更多独有解释量；[R09](#ref-r09) 知觉组织综述及关系改动/不同任务实验只支持描述线索。|显著图最多定位待查区域，不作为构图分、偏好或意图。对授权素材的非破坏性对照（不是新闻原片）改变遮挡/视线/接触点，若人审关系不变而算法分大变，则代理被证伪。真实新闻原片绝不为试验改写。|
|EA02：平衡、三分、中心、裁切不是普适函数，E2|[R05](#ref-r05) 的风景位置实验与跨作品三分研究互作限制；[R07](#ref-r07) 平衡质心观察相关在同图干预中不成立、摆放与评成图的方法影响答案。何藩强裁切艺术实例 [A15](#ref-a15) 不授权新闻摆布。|分别盲评原片和多个备选裁切；不要偷给作者裁切、固定框或中心偏好的加分。已知任务一致时才比较关系能否读到，裁切版是独立证据，原片不改。|
|EA03：真实变体/风格有多种合理答案，E2/E4|[R08](#ref-r08)：Vissers 与 Wagemans 2023，21组专业原图/作者真实变体，187人；原图仅12/21组为最受偏好；2026极简/密集研究（30人、仅摘要）显示眼动过程有差异而美感未检出显著差异，非等效结论。|以同组随机配对和必留集合验证；作者原图、比赛获认可者、最大面积主体都不是真值。易看、快看、愿留分别询问；保留多条阅读路径。|
|EA04：E3 的表达与 T3/T5 技术要求分轨记录，不等同（可相关）|[R24](#ref-r24) 对比偏好实验（22人、499自然图），颜色/饱和与图像内容交互；[R10](#ref-r10) 同图摄影质量/审美评价相关但不相同，有争议黑白风格和参与者任务采样差异影响结果。|同一底图固定解码链，随机低/常/高对比或灰阶/彩色交互，询问具体选择对表达有何帮助；不从肤色、亮度或饱和度推审美等级。不得把未显著差异说成等效。|
|EA05：解释和选择来自任务，不是观察者身份或意见数量|[R03](#ref-r03) 个别偏好及领域差异；[R25](#ref-r25) 早期群组眼动差异与相似材料中未复现结果不能转为个体规则；[R10](#ref-r10) 照片评论数据、[R04](#ref-r04) 属性排序研究提供可分析属性或理由，不是审美真值，两者仍需在真实用户用途下验证。|不按国籍、肤色、推断的文化习惯改变权重。意见分布、任务负责人判断、用户保护分别保留。评语语气、长度、赞数不是分数。|
|EA06：组照、标题与作者/编辑意图|[A09]、[A16](#ref-a16) 的档案/系列说明；[R26](#ref-r26) 真实概念标题对兴趣/偏好影响（摘要），不证明所有文字有益。|先记录盲看所见，再记录真实说明和语境；若文字是作品的一部分才在该任务中考虑。私密纪念意义不得由像素推断。用“拿掉某帧”后信息变化解释 E5，不自动按文件数或图像相似度去重。|
|EA07：单帧保留与多帧输入是不同构念|[R01]、[R02] 挑系列；[R30](#ref-r30) AAAI 2026 多下游任务研究，BI-SQA 基于 Triage/SPAQ 重构、部分为视觉归组，非独立真实连拍外测。|设 task_mode=single_keep / narrative_series / fusion_inputs；第三类保留互补帧集合，另评组内覆盖、对齐风险、关键动作与已授权目标下游效果，不以一张的清晰度或技术代理决定删除其他帧。|
|EA08：竞赛得分不等于质量定义|C07 PPA 四项25、C03 RPS 整体资格、[C09](#ref-c09) NPPA 2027 初轮整体1–10/后续讨论，彼此制度不同。同一作品可能符合一个比赛而不适合另一个。|按下述任务冲突表记录资格。以独立人审的具体用途成功率验证每轴；必须展示与不该推断的量无关的反例。高一致率不是高效度；相关性不是可交换量尺。|

### 8.2 竞赛和专业交付的具体冲突（按用途审查）

|场景|规则证据|仅在特定用途生效|
|---|---|---|
|航空、体育、交通|[C08](#ref-c08) Aviation Week 2026（历史届）技术品质/构图/原创性，无公布通用权重；Photo Illustration 允许本人多重曝光/拼贴；[C09](#ref-c09) NPPA Action/Feature 与 Portrait/Personality 分任务|飞机尾号/结构记录与飞行表现场景另约定；体育动作/即时反应与场外特写分任务。获奖史、版权或提交时窗独立资格。|
|新闻与创作|[C09](#ref-c09) NPPA 2027 区分新闻禁摆拍与明确标注的正式肖像、正常色调与受限克隆处理、生成式AI降噪禁令；[C08](#ref-c08) 创意类别处理不同|不可从“像摆拍/像AI”判不合规；需要原片/图注/处理记录。禁止生成式AI降噪不能写成传统降噪一律禁止。|
|科学图版与科研赛事|[C10](#ref-c10) Royal Society 2026 艺术吸引力与科学现象、处理声明及该届假色限制；Nature Portfolio 期刊 Microscopy 可允许按条件披露假色、非线性或特定单通道处理|竞赛不允许的创作方式不必然否定科研期刊图版。科学图应另核原片、方法与比例/颜色说明；不以视觉满意度证明现象或结论。|
|商品与艺术静物|[C06](#ref-c06) GS1 5.1.0 固定版 §2.1–2.3/3.1–3.4（印刷 pp.20–25）、§5.7（pp.46–47）：目录主图、Web、独立产品与氛围图类型不同|先问指定商品类型/用途；反光/色偏妨碍文字可影响目录符合性，但氛围图可非主产品特写，每种类别单独验收。|
|组照文件、广告、美术|[C05] Sony 2027 Series 5–10幅；[C11](#ref-c11) Communication Arts 2027 同 campaign 最多5幅，摄影不等于排版/广告美术指导；[C12](#ref-c12) Foam Talent 2026 项目与说明、二联三联可共享一个文件|按叙事或委托角色，而非文件数或最锐一张；艺术史/个人表达可作人审任务信息，不是设备或图像异常的模型加分。|
|是否曾获奖与图像处理|[C13](#ref-c13) Sony 2027 Single Image Creative 的抽象/拼接/复合及当届获奖作规则；[C01] WPY 第63届偏好未获奖；[C10] Royal Society 2026 有其他比赛获奖作品排除规定|只可核对指定赛制和版本，不能取消非参赛照片价值或把三种制度合并成通用资格评分。|

### 8.3 评估登记卡（待实施）

每条未来算法建议单独登记 `hypothesis_id / target_axis / intended_decision / unit / required_observations / disallowed_inference / opposing_evidence / falsification_case / test_split / risk_coverage / result_status`。示例 EA01：目标只定位关系待核 ROI，不推断审美；若显著图变化、任务关系不变而候选决策翻转，记录失败；目前状态 proposed_only。对新研究先复核源文/出版状态、数据与方法边界、是否有更强反例。说明性案例可反驳“永远/必须”这类绝对规则，不能给经验发生率。所有现有 Grade 锚点都是 H 工程提案；技术量尺及盲测细化见姐妹文档 §6、§9。

<a id="references"></a>
## 9. References / 参考书目

参考书目采用统一作者/机构、日期/版次、原标题、刊物或发布者、DOI（可核实者）或稳定 URL、具体核查范围的格式。**全部条目核查日：2026-12-30（Sydney；UTC 2026-12-29，含当天两轮研究）**。无公开日期或尚不能确认的页码、DOI、作者全名不猜；作者依可核实正式书目署名（部分为首字母）。同一研究的作者页、摘要、预印本、正式版为一个条目的不同入口，不重复计作独立证据；同一来源组含不同材料时用 a/b/c 子号。动态规则须以该届正式页及后续版本为准；参考入口可访问不等于取得完整条款或图像授权。

<a id="ref-a01"></a>

- **A01** [I] J. Paul Getty Museum. *Exploring Photographs: Background information / Ways of Seeing*. Education at the Getty，网页日期未标。 [J. Paul Getty Museum · Exploring Photographs / Ways of Seeing](https://www.getty.edu/education/for_teachers/curricula/exploring_photographs/background1.html)。核查级别/定位：博物馆教材；观察、形式、解释段。

<a id="ref-a02"></a>

- **A02** [I] Singapore Art Museum. *Hiroshi Sugimoto: Form Is Emptiness*. 展览 2026-05-29—2026-10-11；网页日期未标。 [Singapore Art Museum · Hiroshi Sugimoto: Form Is Emptiness](https://www.singaporeartmuseum.sg/art-events/exhibitions/hiroshi-sugimoto)。核查级别/定位：一手策展说明，展览已结束。

<a id="ref-a03"></a>

- **A03** [I] Alex Webb（摄影）；Magnum Photos（发布）. *The Suffering of Light*. 作品专题，网页日期未标。 [Magnum Photos · Alex Webb: The Suffering of Light](https://www.magnumphotos.com/arts-culture/alex-webb-the-suffering-of-light/)。核查级别/定位：作品/作者机构页。

<a id="ref-a04"></a>

- **A04** [I] The Metropolitan Museum of Art. *Bernd & Hilla Becher*. 展览 2022-07-15—2022-11-06。 [The Met · Bernd & Hilla Becher](https://www.metmuseum.org/exhibitions/becher)。核查级别/定位：展览档案，类型学说明。

<a id="ref-a05"></a>

- **A05** [I] Zanele Muholi（摄影）. *Somnyama I, Paris, from the series Somnyama Ngonyama (Hail the Black Lioness)* (2014). Princeton University Art Museum，馆藏号 2021-226；网页日期未标。 [Princeton University Art Museum · Muholi, Somnyama I, Paris](https://artmuseum.princeton.edu/art/collections/objects/138542)。核查级别/定位：馆藏条目、作品说明。

<a id="ref-a06"></a>

- **A06** [I] Tomasz Michalski（摄影）. *Grey Heron Evening*. Natural History Museum, Wildlife Photographer of the Year, 2026，15–17 岁组 Highly Commended。 [Natural History Museum · Grey Heron Evening](https://www.nhm.ac.uk/wpy/gallery/2026-grey-heron-evening)。核查级别/定位：官方图录的作品说明、作者说明；奖项不是收敛证据。

<a id="ref-a07"></a>

- **A07** [I] Man Ray (Emmanuel Radnitzky)（创作）. *Rayograph* (1923). Museum of Modern Art (MoMA)，馆藏页，网页日期未标。 [MoMA · Man Ray, Rayograph](https://www.moma.org/collection/works/44658)。核查级别/定位：作品材质及工艺。

<a id="ref-a08"></a>

- **A08** [I] Alex Dennett. *A note on print types*. The Irving Penn Foundation, 2017-04-14。 [Irving Penn Foundation · A note on print types](https://irvingpenn.org/news/2017/3/22/a-note-on-print-types)。核查级别/定位：专业工艺说明。

<a id="ref-a09"></a>

- **A09** [I] Katy Hessel. *Carrie Mae Weems on the Everyday Experiences of Black Women at the Kitchen Table*. National Gallery of Art, 2023-02-23；讨论 1990 年作品系列。 [National Gallery of Art · Carrie Mae Weems and the Kitchen Table](https://www.nga.gov/stories/articles/carrie-mae-weems-everyday-experiences-black-women-kitchen-table)。核查级别/定位：策展/艺术史文章。

<a id="ref-a10"></a>

- **A10** [I] 國立歷史博物館（发布）. *潛江曉汲*. 藏品编号 87-00262；1998 为捐赠年，创作日期及网页日期未据此确定。 [国立历史博物馆 ·《潛江曉汲》](https://collections.culture.tw/nmh_collectionsweb/Collection?GID=MQMWMFMXM4)。核查级别/定位：馆藏说明；三负片/留白。

<a id="ref-a11"></a>

- **A11** [I] San Francisco Museum of Modern Art. *Focus on Japanese Photography*. 项目导言 2017-11，具体条目日期未标。 [SFMOMA · Focus on Japanese Photography](https://www.sfmoma.org/publication/focus-japanese-photography/)。核查级别/定位：Provoke 风格、Farewell Photography 条目。

<a id="ref-a12"></a>

- **A12** [P] Dave Black（摄影方法）；Nikon USA（发布）. *10 Tips for Better Camera Panning*. 日期未标。 [Nikon · Dave Black: 10 Tips for Better Camera Panning](https://www.nikonusa.com/learn-and-explore/c/tips-and-techniques/10-tips-for-better-camera-panning)。核查级别/定位：专业经验教学；厂商页。

<a id="ref-a13"></a>

- **A13** [P] Moose Peterson（摄影方法）；Nikon USA（发布）. *Taking Great Photographs at Airshows*. 日期未标。 [Nikon · Moose Peterson: Taking Great Photographs at Airshows](https://www.nikonusa.com/learn-and-explore/c/tips-and-techniques/taking-great-photographs-at-airshows)。核查级别/定位：专业经验教学；厂商页。

<a id="ref-a14"></a>

- **A14** [I] Museum of Modern Art (MoMA). *Karl Blossfeldt*. 艺术家与作品索引；列作品年代，网页日期未标。 [MoMA · Karl Blossfeldt](https://www.moma.org/artists/24413-karl-blossfeldt)。核查级别/定位：馆藏实例。

<a id="ref-a15"></a>

- **A15** [I] E. Oredsson. (2018-09-27). *10 Facts about the Photographer Who Captured 1950s and ’60s Hong Kong*. M+ Magazine。 [来源](https://www.mplus.org.hk/en/magazine/10-facts-about-the-photographer-who-documented-1950s-and-60s-hong-kong/)。核查级别/定位：何藩 School is Over 裁切与 On the Stage of Life 摆布作品案例。

<a id="ref-a16"></a>

- **A16** [I] Library of Congress. *Exploring Contexts*. American Women: Prints and Photographs，页面日期未标。 [来源](https://guides.loc.gov/american-women-prints-photographs/understanding-pictorial-collections/contexts)。核查级别/定位：档案照片的来源、序列及上下文。

<a id="ref-c01"></a>

- **C01** [N] Natural History Museum. *Wildlife Photographer of the Year: Adult competition rules*. 2027（第63届）在线规则，§5(6–7)、§6(2)；页面日期未标。 [NHM · Adult competition rules](https://www.nhm.ac.uk/wildlife-photographer-of-the-year/competition/rules.html)；[第63届公告](https://www.nhm.ac.uk/press-office/press-releases/wildlife-photographer-of-the-year-launches-sixty-third-competiti.html)。核查级别/定位：官方规则；参赛时复查届次。

<a id="ref-c02"></a>

- **C02a** [N] World Press Photo. *2027 Contest – Judging Procedures*. 2027 届规则，§E，印刷 p. 8 / PDF 第 9 页。 [2027 Contest – Judging Procedures §E（印刷 p.8 / PDF 第 9 页）](https://www.worldpressphoto.org/getmedia/c8b89379-ddd1-45cb-ae2f-21985c21cc74/2027-Contest-Judging-Procedures.pdf#page=9)。核查级别/定位：官方 PDF 的评审段。
- **C02b** [N] World Press Photo. *2027 Contest verification process: How is manipulation detected?*. 2027 届网站核验流程。 [原始图核验流程](https://www.worldpressphoto.org/contest/verification-process/how-is-manipulation-detected)。核查级别/定位：主办方原件审查说明。

<a id="ref-c03"></a>

- **C03** [N] Royal Photographic Society. *Associate*. 2027 资格评估框架。 [Royal Photographic Society · Associate](https://rps.org/qualifications/associate/)。核查级别/定位：官方资格页，目的、一致、六方面综合。

<a id="ref-c04"></a>

- **C04** [N] World Sports Photography Awards. *FAQs*. 2027 届在线常见问题，网页日期未标。 [World Sports Photography Awards · FAQs](https://worldsportsphotographyawards.com/footer/faqs)。核查级别/定位：主办方规则/评审说明。

<a id="ref-c05"></a>

- **C05** [N] World Photography Organisation. *Sony World Photography Awards: Series competition (Previously Professional competition)*. 2027 届。 [World Photography Organisation · Sony World Photography Awards Series](https://www.worldphoto.org/sony-world-photography-awards/series)。核查级别/定位：类别规则；数量和说明。

<a id="ref-c06"></a>

- **C06** [N] GS1 AISBL. *GS1 Product Image Standard*, Release 5.1.0，2026-09 ratified；2026-10-19 发布固定版（§1.2、1.4、1.5）。 [GS1 · Product Image Standard](https://ref.gs1.org/standards/product-image-specification/)；[固定版 5.1.0](https://ref.gs1.org/standards/product-image-specification/5.1.0/)。核查级别/定位：行业数据交换规范；仅特定用途。

<a id="ref-c07"></a>

- **C07** [N] Professional Photographers of America. *IPC Resources*. 2027 International Photographic Competition，首轮计分段。 [Professional Photographers of America · IPC Resources](https://www.ppa.com/events/photo-competitions/ipc-resources)。核查级别/定位：官方规则；与 Merit Image Review 分开。

<a id="ref-c08"></a>

- **C08** [N] Aviation Week & Space Technology. *2026 Photo Contest Rules And Terms*. §3、4、7；2026-05-07—10-19，已结束。 [来源](https://aviationweek.com/aviation-week-space-technology/photo-contest/photo-contest-terms-conditions)。核查级别/定位：当届竞赛规则/评审，非下届条件。

<a id="ref-c09"></a>

- **C09a** [N] National Press Photographers Association (NPPA). *About the 2027 Best of Photojournalism Competition*. Judging Process。 [来源](https://bop.nppa.org/2027/about-the-best-of-photojournalism-competition)。核查级别/定位：官方评审程序，首轮整体分，后续讨论。
- **C09b** [N] NPPA. *2027 Entry Rules and Ethics Guidelines*. Making/Capturing the Image, Post-production, Generative AI Statement。 [来源](https://bop.nppa.org/2027/technical-guidelines/)。核查级别/定位：官方规则，限定参赛新闻/肖像行为和处理。
- **C09c** [N] National Press Photographers Association. *Still Photojournalism Division – 2027 Categories*. 2027届导言及 Sports Action, Sports Feature, Portrait/Personality, Science。 [来源](https://bop.nppa.org/2027/still-photojournalism/)。核查级别/定位：同赛制不同任务，分类非质量分。

<a id="ref-c10"></a>

- **C10a** [N] The Royal Society. *2026 Publishing Photography Competition — Terms and conditions*. §11、14–20。2026届已结束。 [来源](https://royalsociety.org/journals/publishing-activities/photo-competition/terms-conditions/)。核查级别/定位：当届比赛规则；技术过程声明、艺术/科学两方面及假色限制。
- **C10b** [N] Nature Portfolio. *Image integrity and standards*. 在线编辑政策，Microscopy 段，网页动态更新。 [来源](https://www.nature.com/nature-portfolio/editorial-policies/image-integrity)。核查级别/定位：期刊图像规范；允许有条件披露的假色等，非艺术评价。

<a id="ref-c11"></a>

- **C11** [N] Communication Arts. *2027 Photography Competition*. FAQ，2027 届。 [来源](https://www.commarts.com/competition/2027-photography)。核查级别/定位：官方比赛；同 campaign 分组/数量、两轮评核。

<a id="ref-c12"></a>

- **C12** [N] Foam Fotografiemuseum Amsterdam. *Foam Talent Call 2026*. FAQ / Selection process，已结束。 [来源](https://www.foam.org/talent/foam-talent-call-2026?form=talent)。核查级别/定位：项目/作品集选择；文件数与图数并非同义。

<a id="ref-c13"></a>

- **C13** [N] World Photography Organisation. *Sony World Photography Awards: Single Image*. 2027 届，Creative 等类别。 [来源](https://www.worldphoto.org/sony-world-photography-awards/single-image)。核查级别/定位：官方规则；与 Series 分开，特定条件允许复合。

<a id="ref-r01"></a>

- **R01** [R] Huiwen Chang, Fisher Yu, Jue Wang, Douglas Ashley, Adam Finkelstein. (2016). *Automatic Triage for a Photo Series*. ACM Transactions on Graphics 35(4), Article 148 (SIGGRAPH). DOI 10.1145/2897824.2925908。 [Chang 等 · Automatic Triage for a Photo Series](https://collaborate.princeton.edu/en/publications/automatic-triage-for-a-photo-series/)；[作者项目页](https://pixl.cs.princeton.edu/pubs/Chang_2016_ATF/index.php)；[作者预印本](https://gfx.cs.princeton.edu/gfx/pubs/Chang_2016_ATF/chang2016-triage-preprint.pdf#page=1)。核查级别/定位：首要研究对象为近冗余系列；查作者预印本，机构网页直达曾不稳。

<a id="ref-r02"></a>

- **R02** [R] Baoyuan Wang, Noranart Vesdapunt, Utkarsh Sinha, L. Zhang. (2020; online 2019-12-03). *Real-Time Burst Photo Selection Using a Light-Head Adversarial Network*. IEEE Transactions on Image Processing 29, pp. 3065–3077. DOI 10.1109/TIP.2019.2955563（以 IEEE 正式四作者版为准，PubMed 早期条目三作者）。 [Wang 等 · Real-Time Burst Photo Selection](https://www.microsoft.com/en-us/research/publication/real-time-burst-photo-selection-using-a-light-head-adversarial-network/)；[PubMed 论文书目/摘要](https://pubmed.ncbi.nlm.nih.gov/31804935/)；[IEEE 正式书目](https://ieeexplore.ieee.org/abstract/document/8920214)。核查级别/定位：摘要核对；移动相机 burst，非专业 RAW 通用准确率。

<a id="ref-r03"></a>

- **R03a** [R] Yuzhe Yang, Liwu Xu, Leida Li, Nan Qie, Yaqian Li, Peng Zhang, Yandong Guo. (2022). *Personalized Image Aesthetics Assessment With Rich Attributes*. Proceedings of CVPR 2022, pp. 19861–19869. DOI 10.1109/CVPR52688.2022.01924。 [Yang 等 · Personalized Image Aesthetics Assessment With Rich Attributes](https://openaccess.thecvf.com/content/CVPR2022/papers/Yang_Personalized_Image_Aesthetics_Assessment_With_Rich_Attributes_CVPR_2022_paper.pdf)。核查级别/定位：正式会议开放论文；PARA；数据来源 §3、PDF 第4页。
- **R03b** [R] Edward A. Vessel, Natalia Maurer, Alexander H. Denker, G. Gabrielle Starr. (2018). *Stronger shared taste for natural aesthetic domains than for artifacts of human culture*. Cognition 179, pp. 121–131. DOI 10.1016/j.cognition.2018.06.009。 [Vessel 等 · Stronger shared taste…](https://pubmed.ncbi.nlm.nih.gov/29936343/)。核查级别/定位：PubMed 书目/摘要；领域与个体差异。

<a id="ref-r04"></a>

- **R04a** [R] Shu Kong, Xiaohui Shen, Zhe Lin, Radomir Mech, Charless Fowlkes. (2016). *Photo Aesthetics Ranking Network with Attributes and Content Adaptation*. ECCV 2016, LNCS 9905, pp. 662–679, Springer. DOI 10.1007/978-3-319-46448-0_40。 [Kong 等 · Photo Aesthetics Ranking Network with Attributes and Content Adaptation](https://vision.ics.uci.edu/papers/photo-aesthetics-ranking-network-with-attributes-and-content-2016/)。核查级别/定位：作者机构论文元数据/摘要；AADB。
- **R04b** [D] Shu Kong 等（作者发布库）. *deepImageAestheticsAnalysis*. ECCV 2016 配套 AADB，公开仓库文档，更新日期随仓库。 [作者发布说明](https://github.com/aimerykong/deepImageAestheticsAnalysis)。核查级别/定位：作者使用条款；不等同授权训练/再分发。

<a id="ref-r05"></a>

- **R05a** [R] Kamila Svobodova, Petr Sklenicka, Kristina Molnarova, Jiri Vojar. (2014). *Does the composition of landscape photographs affect visual preferences? The rule of the Golden Section and the position of the horizon*. Journal of Environmental Psychology. DOI 10.1016/j.jenvp.2014.01.005。 [Svobodova 等 · Does the composition of landscape photographs affect visual preferences?](https://www.sciencedirect.com/science/article/abs/pii/S0272494414000085)。核查级别/定位：出版社摘要/索引，特定风景刺激。
- **R05b** [R] Seyed Ali Amirshahi, Gregor Uwe Hayn-Leichsenring, Joachim Denzler, Christoph Redies. (2014). *Evaluating the Rule of Thirds in Photographs and Paintings*. Art & Perception 2, pp. 163–182. DOI 10.1163/22134913-00002024。 [Amirshahi 等 · Evaluating the Rule of Thirds in Photographs and Paintings](https://doi.org/10.1163/22134913-00002024)；[作者机构全文](https://www.uniklinikum-jena.de/anatomie1_media/Inhalte/AmirshahiARTP2014-font-14.pdf#page=1)。核查级别/定位：作者机构全文；行为判断与计算指标对照。

<a id="ref-r06"></a>

- **R06a** [R] John M. Henderson, Taylor R. Hayes. (2017). *Meaning-based guidance of attention in scenes as revealed by meaning maps*. Nature Human Behaviour 1, pp. 743–747. DOI 10.1038/s41562-017-0208-0。 [来源](https://trhayes.org/publication/hendersonhayes17/HendersonHayes17.pdf#page=1)。核查级别/定位：作者全文；场景注视预测，不是画作价值。
- **R06b** [R] Maarten Leemans, Claudia Damiano, Johan Wagemans. (2024). *Finding the meaning in meaning maps: Quantifying the roles of semantic and non-semantic scene information in guiding visual attention*. Cognition 247, 105788. DOI 10.1016/j.cognition.2024.105788。 [来源](https://www.sciencedirect.com/science/article/abs/pii/S001002772400074X)。核查级别/定位：出版社/摘要；控制信息量后意味不同，非审美真值。

<a id="ref-r07"></a>

- **R07a** [R] I. C. McManus, K. Stöver, D. Kim. (2011). *Arnheim’s Gestalt theory of visual balance: Examining the compositional structure of art photographs and abstract images*. i-Perception 2(6), pp. 615–647. DOI 10.1068/i0445aap。 [来源](https://journals.sagepub.com/doi/10.1068/i0445aap)。核查级别/定位：观察关联和同图干预结果分开。
- **R07b** [R] R. Hübner. (2025). *Preference for symmetry, balance, or proximity in picture aesthetics depends on the method of evaluation*. i-Perception 16(6), pp. 1–20. DOI 10.1177/20416695251381548。 [来源](https://journals.sagepub.com/doi/full/10.1177/20416695251381548)。核查级别/定位：出版社全文；摆放/成图判断实验与任务有关。

<a id="ref-r08"></a>

- **R08a** [R] N. Vissers, J. Wagemans. (2023). *The Photographer’s Visual Grammar: Visual Rightness and Aesthetics of Artistic Photographs*. Art & Perception 11, pp. 226–269. DOI 10.1163/22134913-BJA10047。 [来源](https://lirias.kuleuven.be/retrieve/b619c2ef-f5c3-45b3-a5f1-0c162e97550b#page=1)。核查级别/定位：作者机构刊本；21组赛事原片和真实变体，187人。
- **R08b** [R] H.-C. Chuang, J.-C. Wang. (2026-10-19 online first). *Is Less More? Exploring the Visual Processes of Minimalist and Complex Photography Through Eye Tracking and EEG*. Perceptual and Motor Skills. DOI 10.1177/00315125261501784。 [来源](https://journals.sagepub.com/doi/10.1177/00315125261501784)。核查级别/定位：仅出版社摘要；30人，未检出美感显著差异≠等效，数据未公开。

<a id="ref-r09"></a>

- **R09a** [R] Johan Wagemans, James H. Elder, Michael Kubovy, Stephen E. Palmer, Mary A. Peterson, Manish Singh, Rüdiger von der Heydt. (2012). *A century of Gestalt psychology in visual perception: I. Perceptual grouping and figure-ground organization*. Psychological Bulletin 138(6), pp. 1172–1217. DOI 10.1037/a0029333。 [来源](https://pubmed.ncbi.nlm.nih.gov/22845751/)。核查级别/定位：综述，知觉组织并非评分函数。
- **R09b** [R] S. Murlidaran, M. P. Eckstein. (2026; online 2025-12-21). *Eye movements during free viewing to maximize scene understanding*. Nature Communications 17, 940. DOI 10.1038/s41467-025-67673-w。 [来源](https://pmc.ncbi.nlm.nih.gov/articles/PMC12830957/pdf/#page=1)。核查级别/定位：18组成对场景、四任务各50人；细微关系与理解相关，不推断作者意图。

<a id="ref-r10"></a>

- **R10a** [R] D. Vera Nieto, L. Celona, C. Fernández Labrador. (2022). *Understanding Aesthetics with Language: A Photo Critique Dataset for Aesthetic Assessment*. NeurIPS 35, Datasets and Benchmarks. DOI 10.52202/068431-2475。 [来源](https://proceedings.neurips.cc/paper_files/paper/2022/hash/dcd18e50ebca0af89187c6e35dabb584-Abstract.html)。核查级别/定位：正式会议研究；评论可审计但意见并非真值。
- **R10b** [R] Iria Santos, Miguel A. Casal, João Correia, Álvaro Torrente-Patiño, Penousal Machado, Juan Romero. (2024). *Towards Robust Evaluation of Aesthetic and Photographic Quality Metrics: Insights from a Comprehensive Dataset*. Complexity, 8223586. DOI 10.1155/2024/8223586。 [来源](https://onlinelibrary.wiley.com/doi/10.1155/2024/8223586)。核查级别/定位：§4–6；同图不同评价目标、有争议风格及采样局限。

<a id="ref-r24"></a>

- **R24a** [R] O. Cherepkova, S. A. Amirshahi, M. Pedersen. (2024). *Individual contrast preferences in natural images*. Journal of Imaging 10(1), 25. DOI 10.3390/jimaging10010025。 [来源](https://www.mdpi.com/2313-433X/10/1/25)。核查级别/定位：22 人、499 图；个人对比度偏好不等于全局技术标准。
- **R24b** [R] C. Lin, S. Mottaghi, L. Shams. (2024; online 2023-08-24). *The effects of color and saturation on the enjoyment of real-life images*. Psychonomic Bulletin & Review 31(1), pp. 361–372. DOI 10.3758/s13423-023-02357-4。 [来源](https://link.springer.com/article/10.3758/s13423-023-02357-4)。核查级别/定位：三实验；内容情感与饱和度关系，愉悦不等于照片价值。

<a id="ref-r25"></a>

- **R25a** [R] H. F. Chua, J. E. Boland, R. E. Nisbett. (2005). *Cultural variation in eye movements during scene perception*. PNAS 102(35), pp. 12629–12633. DOI 10.1073/pnas.0506162102。 [来源](https://websites.umich.edu/~jeboland/ChuaBolandNisbett05.pdf#page=1)。核查级别/定位：作者全文；群体任务观测，不可用于个体归类。
- **R25b** [R] K. Evans, C. M. Rotello, X. Li, K. Rayner. (2009). *Scene perception and memory revealed by eye movements and receiver-operating characteristic analyses: Does a cultural difference truly exist?* Quarterly Journal of Experimental Psychology 62(2), pp. 276–285. DOI 10.1080/17470210802373720。 [来源](https://www.tandfonline.com/doi/abs/10.1080/17470210802373720)。核查级别/定位：相似任务未复现某些群体差异，不能据文化标签推偏好。

<a id="ref-r26"></a>

- **R26** [R] G. Durán-Barraza, D. Ghadiyaram, M. A. Peterson. (2023; online 2022-03-11). *Effects of conceptual titles on the aesthetic appreciation of artistic photographs*. Empirical Studies of the Arts 41(1), pp. 157–187. DOI 10.1177/02762374221082505。 [来源](https://journals.sagepub.com/doi/abs/10.1177/02762374221082505)。核查级别/定位：出版社摘要；真实标题与观察条件，兴趣非客观真值。

<a id="ref-r30"></a>

- **R30** [R] X. Liang, L. Jiang, M. Qiao, Y. Guo, Y. Zhang, X. Deng, S. Li, Y. Liu, M. Xu. (2026). *Burst Image Quality Assessment: A New Benchmark and Unified Framework for Multiple Downstream Tasks*. Proceedings of the AAAI Conference on Artificial Intelligence 40(9), pp. 6880–6888. DOI 10.1609/AAAI.V40I9.37621。 [会议原文](https://ojs.aaai.org/index.php/AAAI/article/download/37621/41583#page=1)。核查级别/定位：公开会议原文派生集分析（pp. 6881–6882 / PDF 第3页）；单帧与多帧下游目标不同、来源集重构非独立。
