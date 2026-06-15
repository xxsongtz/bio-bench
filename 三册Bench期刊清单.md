# 生物统计 Bench 三册期刊清单

> 用于构建生物统计领域 LLM 评测基准（Bench）的权威期刊来源清单。
> 按 **应用方法体系** 划分为三册，而非按"研究对象"划分。

---

## 📑 目录

- [分册总览](#分册总览)
- [📕 Bench-Clinical（临床 / 流病 / 公共卫生应用）](#-bench-clinical临床--流病--公共卫生应用)
- [📗 Bench-Genomics（组学 / 生信应用）](#-bench-genomics组学--生信应用)
- [📘 Bench-Method（统计 / 计算方法学创新）](#-bench-method统计--计算方法学创新)
- [跨册期刊归属说明](#跨册期刊归属说明)

---

## 分册总览

| 分册 | 定位 | 题面形式 | 主要考点 | 主源期刊数量 |
|------|------|---------|---------|------------|
| 📕 **Bench-Clinical** | 临床/流病/公卫应用 | 题面 + 标准答案 | Cox / PSM / IPW / IV / MR / DiD / 生存分析 | 主力 7 + 候选 5 |
| 📗 **Bench-Genomics** | 组学/生信应用 | 题面 + 答案（含工具名） | DESeq2 / Seurat / GWAS-LMM / fine-mapping | 主力 6 + 候选 5 |
| 📘 **Bench-Method** | 统计方法学创新 | 方法理解 / 方法适用 / 方法批判 | 理解力 + 场景匹配 + 批判性思维 | 主力 6 + 候选 ~10 |

> ⚠️ **关键原则**：分册的本质是分"方法方言"，不是分"研究对象"。
> 例如：用 NHANES 做"血脂 vs 心血管病"的研究 → Bench-Clinical；
> 用单细胞测序研究人类疾病机制 → Bench-Genomics。
> **同一篇论文在不同册中可能从"杂质"变"主菜"**——方法论文在前两册是噪声，在第三册是核心样本。

---

## 📕 Bench-Clinical（临床 / 流病 / 公共卫生应用）

### 🥇 第 1 档 主力（顶刊，应用论文为主，方法规范）

| 期刊 | 影响因子 | 定位 | 推荐理由 | 网址 |
|------|---------|------|---------|------|
| **NEJM**（New England Journal of Medicine） | ~96 | 临床医学顶刊 | RCT 主结果 / 大型观察性研究，方法极规范 | https://www.nejm.org |
| **The Lancet** | ~98 | 临床医学顶刊 | 全球队列研究多，方法标准化 | https://www.thelancet.com |
| **JAMA** | ~63 | 临床医学顶刊 | RCT + 大数据观察性研究 | https://jamanetwork.com/journals/jama |
| **BMJ**（British Medical Journal） | ~94 | 综合医学 | 方法论意识强，含 *Statistical Notes* 栏目 | https://www.bmj.com |
| **AJE**（American Journal of Epidemiology） | ~5 | 流病顶刊 | 已验证 ⭐⭐⭐⭐⭐，主力题源 | https://academic.oup.com/aje |
| **IJE**（International Journal of Epidemiology） | ~7 | 流病顶刊 | 牛津，大型队列 + 因果方法 | https://academic.oup.com/ije |
| **Annals of Internal Medicine** | ~22 | 临床内科顶刊 | 高质量 RCT 与系统综述 | https://www.acpjournals.org/journal/aim |

### 🥈 第 2 档 候选（中高影响，需轻量过滤）

| 期刊 | 影响因子 | 定位 | 风险 | 网址 |
|------|---------|------|------|------|
| **European Journal of Epidemiology** | ~14 | 欧洲流病顶刊 | 偶有方法论文，需过滤 | https://link.springer.com/journal/10654 |
| **Epidemiology**（LWW） | ~5 | 因果推断重镇 | 方法论文比例 ~40%，需过滤 | https://journals.lww.com/epidem |
| **Journal of Clinical Epidemiology** | ~7 | 临床流病 | 含报告规范类文章，需过滤 | https://www.sciencedirect.com/journal/journal-of-clinical-epidemiology |
| **Pharmacoepidemiology and Drug Safety** | ~2 | 药物流病 | 应用为主，方法较固定 | https://onlinelibrary.wiley.com/journal/10991557 |
| **Circulation / JAMA 子刊系列** | varies | 各专科顶刊 | 适合做"专科分册"扩展 | https://www.ahajournals.org/journal/circ |

### ⚠️ 第 3 档 谨慎使用

| 期刊 | 处理建议 |
|------|---------|
| **BMC Medical Research Methodology** | 方法论占比 90%+，仅作 §Application 拆解；或归入 Bench-Method |
| **Trials**（BMC） | 仅取 article-type = `Research`（results 类），排除 `Study Protocol` |

### Bench-Clinical 主要考点

- **生存分析**：Cox 比例风险模型、Kaplan-Meier、竞争风险
- **因果推断**：倾向得分（PSM / IPW）、工具变量（IV）、孟德尔随机化（MR）、双重差分（DiD）、断点回归（RDD）、目标试验仿真（target trial emulation）
- **关联分析**：逻辑回归、修正泊松回归、线性混合模型、广义估计方程（GEE）
- **缺失数据**：多重插补、IPCW
- **RCT 分析**：ITT、PP、敏感性分析、协变量调整

---

## 📗 Bench-Genomics（组学 / 生信应用）

### 🥇 第 1 档 主力（应用为主，权威性高）

| 期刊 | 影响因子 | 定位 | 推荐理由 | 网址 |
|------|---------|------|---------|------|
| **Nature Genetics** | ~31 | 基因组学顶刊 | GWAS / fine-mapping / 群体遗传学应用 | https://www.nature.com/ng |
| **Genome Biology** | ~12 | 基因组学应用 | 单细胞 / 多组学应用为主，强制数据公开 | https://genomebiology.biomedcentral.com |
| **GigaScience** | ~11 | 数据驱动应用 | ⭐⭐⭐⭐ 每篇带 GigaDB 数据 + 代码，复现包最完整 | https://academic.oup.com/gigascience |
| **American Journal of Human Genetics**（AJHG） | ~9 | 人类遗传学 | 疾病关联应用为主 | https://www.cell.com/ajhg |
| **Genome Research** | ~6 | 基因组学 | 应用 + 算法各占一半，需过滤 | https://genome.cshlp.org |
| **PLOS Genetics** | ~4 | 遗传学应用 | 应用比例高，开放获取 | https://journals.plos.org/plosgenetics |

### 🥈 第 2 档 候选

| 期刊 | 影响因子 | 定位 | 风险 | 网址 |
|------|---------|------|------|------|
| **Cell Genomics** | ~10 | Cell 系新刊 | 综合性强，方法-应用混杂 | https://www.cell.com/cell-genomics |
| **Genome Medicine** | ~12 | 临床基因组 | 桥接 Bench-Clinical 和 Bench-Genomics | https://genomemedicine.biomedcentral.com |
| **Nucleic Acids Research**（NAR） | ~17 | 综合 | 数据库 / 软件论文多，需严格过滤 | https://academic.oup.com/nar |
| **Bioinformatics Advances** | ~2 | 应用补充刊 | NAR 系，应用比例高于母刊 *Bioinformatics* | https://academic.oup.com/bioinformaticsadvances |
| **PLOS Computational Biology** | ~4 | 计算生物 | 应用 ~50%，需双重过滤 | https://journals.plos.org/ploscompbiol |

### ⚠️ 第 3 档 谨慎 / 不收

| 期刊 | 处理建议 |
|------|---------|
| **Bioinformatics**（Oxford） | 软件论文为主（Application Note），不收作为 Bench-Genomics 题源；但**适合作为 Bench-Method 来源** |
| **Nature Methods** | 方法学顶刊，**应归入 Bench-Method** |
| **Briefings in Bioinformatics** | 综述刊，仅作"方法标签字典"参考，不作题源 |

### Bench-Genomics 主要考点

- **差异表达分析**：DESeq2、edgeR、limma-voom（负二项 GLM 族）
- **单细胞分析**：Seurat、Scanpy、scran（聚类、降维、轨迹推断）
- **GWAS**：线性混合模型（LMM, BOLT-LMM, SAIGE）、PRS、fine-mapping（SuSiE, FINEMAP）
- **多组学整合**：MOFA、iCluster、CCA
- **表观遗传**：ChIP-seq peak calling（MACS2）、甲基化分析（minfi）
- **多重检验校正**：FDR / Bonferroni / Storey q-value

> 💡 **特别说明**：基因组类题目的 ground truth 必须采用 **"方法族 + 具体软件"** 双层结构，例如：
> ```yaml
> method_family: ["differential expression"]
> specific_method: ["negative binomial GLM"]
> recommended_tools: ["DESeq2", "edgeR", "limma-voom"]
> ```

---

## 📘 Bench-Method（统计 / 计算方法学创新）

> Bench-Method 不评测"模型对方法对错的判断"，而评测**理解力、场景匹配力、批判性思维**。
> 主推考题形式：**方法理解题** + **方法适用题**（详见下方"建议考题形式"）。

### 🥇 第 1 档 顶级方法学刊（统计学正典）

| 期刊 | 影响因子 | 定位 | 推荐理由 | 网址 |
|------|---------|------|---------|------|
| **JASA**（Theory & Methods） | ~3 | 美国统计学会顶刊 | 通用统计方法 | https://www.tandfonline.com/journals/uasa20 |
| **JASA**（Applications & Case Studies） | ~3 | 同刊应用部分 | 介于方法/应用之间，**桥接价值高** | https://www.tandfonline.com/journals/uasa20 |
| **Biometrika** | ~2 | 英国统计学顶刊 | 理论统计 | https://academic.oup.com/biomet |
| **Annals of Statistics** | ~3 | 数理统计顶刊 | 偏理论，可能过深 | https://imstat.org/journals-and-publications/annals-of-statistics |
| **JRSS-B**（Series B - Methodology） | ~5 | 英皇家统计学会 | 方法学顶刊 | https://academic.oup.com/jrsssb |
| **AOAS**（Annals of Applied Statistics） | ~1.6 | 应用统计 | **方法 + 应用桥接，最适合做方法 bench** | https://imstat.org/journals-and-publications/annals-of-applied-statistics |

### 🥈 第 2 档 生物统计方法刊

| 期刊 | 影响因子 | 定位 | 网址 |
|------|---------|------|------|
| **Biometrics** | ~1.6 | 生物统计方法 | https://onlinelibrary.wiley.com/journal/15410420 |
| **Biostatistics** | ~2 | 牛津，生物统计 | https://academic.oup.com/biostatistics |
| **Statistics in Medicine** | ~2 | 医学统计方法 | https://onlinelibrary.wiley.com/journal/10970258 |
| **Statistical Methods in Medical Research** | ~2 | 医学统计综述 + 方法 | https://journals.sagepub.com/home/smm |
| **Statistics in Biosciences** | ~1 | 生物统计交叉 | https://link.springer.com/journal/12561 |
| **Biometrical Journal** | ~1.5 | 生物统计 | https://onlinelibrary.wiley.com/journal/15214036 |

### 🥈 第 3 档 临床试验方法刊

| 期刊 | 影响因子 | 定位 | 网址 |
|------|---------|------|------|
| **Clinical Trials**（SAGE） | ~2 | 试验方法 | https://journals.sagepub.com/home/ctj |
| **Pharmaceutical Statistics** | ~1.5 | 药统方法 | https://onlinelibrary.wiley.com/journal/15391612 |
| **Journal of Biopharmaceutical Statistics** | ~1.2 | 药统方法 | https://www.tandfonline.com/journals/lbps20 |

### 🥈 第 4 档 计算 / 基因组方法刊

| 期刊 | 影响因子 | 定位 | 网址 |
|------|---------|------|------|
| **Nature Methods** | ~36 | 方法学顶刊（含计算与实验） | https://www.nature.com/nmeth |
| **Bioinformatics**（Oxford） | ~5 | 算法 / 软件论文 | https://academic.oup.com/bioinformatics |
| **Briefings in Bioinformatics** | ~7 | 方法综述 | https://academic.oup.com/bib |

### Bench-Method 建议考题形式

| 形式 | 描述 | Ground Truth 来源 | 难度 | 推荐度 |
|------|------|-----------------|------|--------|
| **形式 1：方法理解题** | 给论文，问其要解决的问题、假设、贡献 | 论文本身的明确陈述 | 低 | ⭐⭐⭐ 建议起步 |
| **形式 2：方法批判题** | 评估方法严谨性，识别局限性 | 真实 referee report / 后续反例论文 | 高 | ⭐⭐ 标注成本高 |
| **形式 3：方法适用题** | 给新方法，问最适合哪类应用场景 | 由方法假设客观决定 | 中 | ⭐⭐⭐⭐ **强推主力** |
| **形式 4：方法复现题** | 给方法 + 代码 + 数据，复现核心结果 | 论文报告的数值（容差 ±5%） | 极高 | ⭐ 仅做 5-10 篇金标 |

---

## 跨册期刊归属说明

某些期刊在不同册中扮演不同角色，特此说明：

| 期刊 | Bench-Clinical | Bench-Genomics | Bench-Method |
|------|:-:|:-:|:-:|
| **Statistics in Medicine** | ❌ 慎用（仅 §App） | — | ✅ 主力 |
| **Biometrics / Biostatistics** | ❌ 慎用（仅 §App） | — | ✅ 主力 |
| **AOAS** | 部分章节可作题源 | 部分章节可作题源 | ✅ 主力 |
| **Nature Methods** | — | ❌ 不作题源 | ✅ 主力 |
| **Bioinformatics** | — | ❌ 不作题源 | ✅ 候选（软件论文） |
| **Briefings in Bioinformatics** | — | ⚠️ 仅作方法标签字典 | ✅ 候选（综述） |
| **BMC Med Res Methodology** | ⚠️ 仅 §App | — | ✅ 候选 |
| **Trials**（BMC） | ⚠️ 仅 results 类 | — | ⚠️ Protocol 类不可用 |

---

## 期刊优先级抓取建议

### 第一阶段（最高 ROI）：先抓三册"主力"清单
- Bench-Clinical: NEJM, Lancet, JAMA, BMJ, AJE, IJE, Annals of Internal Medicine
- Bench-Genomics: Nature Genetics, Genome Biology, GigaScience, AJHG, Genome Research, PLOS Genetics
- Bench-Method: JASA, Biometrika, JRSS-B, AOAS, Biometrics, Nature Methods

### 第二阶段：补充候选档期刊，扩大题量

### 第三阶段：处理跨册期刊与谨慎档，做精细化栏目过滤

---

## 备注

- **影响因子**为近两年 JCR 数据的近似值，仅作参考。
- 网址为期刊官方主页，可用作 Crossref / PubMed 检索的种子链接。
- 后续将基于本清单生成机器可读 YAML（含 ISSN、检索式、栏目过滤规则、摘要关键词）供爬虫使用。

---

*生成时间：2026-06-10*
*基于 6 篇样本验证（4 negative + 2 positive）的初版评级*
