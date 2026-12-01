# 从 APK 定位网络请求 —— 通用逆向方法论

> 用途：拿到一个 App，要搞清楚**它调用哪个服务端、传什么参数、用什么凭据**，
> 以便在我们自己的程序里复刻这个能力。
> 适用于：抓包被 SSL Pinning 挡住、App 是系统应用、无 root、无 frida。
>
> 本文所有步骤与命令都在 vivo 蓝心小V TTS 上完整跑通过（见文末案例回放），
> 但内容刻意写成**与具体产品无关**的通用范式。
>
> 配套工具：`~/.workbuddy/skills/android-private-api-reverse/scripts/`

---

## 0. 先立规矩：五条铁律

1. **抓不到包就转静态分析 + 线上对照**。无 root 时 HTTPS 中间人对系统应用基本无效
   （App 只信系统根证书，`logcat` 不写请求细节，证书探测全 `SSLEOFError`）。
   **别在抓包上耗超过半小时。**
2. **"找不到接口"≠"功能不存在"**。数据可能在 APK 内置常量里，压根不走网络。
3. **「有返回」≠「生效」**。参数被服务端忽略时通常**静默成功**（返回默认结果不报错）。
   必须有对照物（如输出 md5）才能判定。
4. **必须做多维矩阵**。参数之间常是耦合的（A 与 B 要配对），单变量扫会系统性漏掉一半。
5. **结论要标注适用范围**。"某 id 不可用"必须写清试过哪些参数组合 ——
   否则下次会被自己的旧结论误导着放弃。

---

## 1. 全景流程

```
取包 → 定位代码 → 找端点 → 取凭据 → 还原请求 → 验证 → 取语义
 │        │          │         │          │         │        │
adb     raw字节预筛  URL/      manifest   抓字节码    md5      uiautomator
pm path  类名/方法   路由常量   资源/白盒   构造参数    对照法    /resources
 pull                                                          .arsc
```

八步里，**第 5 步（取凭据）和第 6 步（验证）最容易卡住**，
前者是"密钥在哪"，后者是"怎么知道对不对"。

---

## 2. Step 1 · 取包与定位

### 目标
拿到**真正含目标代码**的那个 APK。

### 命令
```bash
adb devices -l                                   # 注意 -l：设备列表是 tab 分隔，匹配 'device ' 会漏判
adb shell "pm list packages | grep -iE '<关键词>'"
adb shell pm path <pkg>                          # 可能 base.apk + split
adb pull "<远程路径>" "<本地路径>"
```

### 关键认知
🔴 **厂商主 APK 未必是目标**。一个功能常被拆在多个包里
（主 App / 能力包 / 系统服务）。**先把候选类名在所有相关包里各 grep 一遍**，
再决定拉哪一个。

> 案例：TTS 的语音引擎类不在 `com.vivo.agent`(6 dex)，而在
> `com.vivo.ai.copilot`(149MB, 11 dex)。先拉错了包，白扫一遍。

### 顺带
APK 里的 `assets/` 常有配置文件（JSON/XML），直接 `zipfile` 遍历即可：
```python
import zipfile
z = zipfile.ZipFile(apk)
[n for n in z.namelist() if n.startswith("assets/") and any(
    k in n.lower() for k in ("config", "list", "engine", "speaker"))]
```

---

## 3. Step 2 · 定位代码（三级漏斗，先粗后细）

### ① 秒级预筛：raw 字节搜
DEX 里的字符串表是**明文 MUTF-8** —— 直接在文件字节里搜，不用解析也能定位。

```bash
python scripts/grepdex.py "目标字符串A" "目标字符串B"
# 输出: dex/classes7.dex  <关键词>  x1
```
命中后**把那个 dex 单独拷到一个目录**，后续只扫它（几十 MB 的 dex 全扫很慢）。

**搜什么**：
- 业务关键词（功能名、字段名）
- 已知的域名片段
- 参数名（`appid` / `engineid` / `token`）
- **错误码 / 常量值**

### ② 类名检索
```bash
python scripts/findcls.py "(Protocol|HostSelector|ConnectionManager|Engine)"
```

### ③ 方法级常量 dump
```bash
python scripts/dump.py  "Lcom/x/Y;"              # 类 → 方法 → 常量（含 static_values）
python scripts/findstr.py "sys.copilot.ws.tts.host"   # 反查：哪些类/方法引用了某字符串
python scripts/dumppkg.py "Lcom/x/pkg/" --all   # 整包字符串（去重）
python scripts/reconstruct.py "Lcom/x/Y;" <method>  # 跟踪寄存器，还原 new X(...) 实参
```

### 判据
**如果一个类里有大量 URL/参数名，但没有任何 `Http`/`Socket`/`ContentResolver` 调用
→ 说明它是"配置常量类"，真正的请求在别处发起。** 用 `findstr` 反查谁引用它。

---

## 4. Step 3 · 手写 DEX 解析（三个必踩的坑）

工具：`scripts/dexdump.py`。**不装 androguard 也够用**，百来行代码，秒级完成。

### 坑 1 · 常量类的值不在方法里
**没有 `<clinit>` 的类**，其 `String`/`int` 常量的值存在
`class_def_item.static_values_off`（class_def 第 8 个 u4）指向的 **`encoded_array`**。

> 症状：dump 出一堆字段名但值全是 `<none>`，或只在别处看到值。
> **只扫方法常量会得出"这个类没有常量"的错误结论。**

### 坑 2 · `encoded_value` 的两条规则
写错就 IndexError 或整体错位。
- `VALUE_NULL(0x1E)` / `VALUE_BOOLEAN(0x1F)` **不消耗任何字节**
  （BOOLEAN 的值在 `value_arg` 里）；只有 BYTE/SHORT/CHAR/INT/LONG/FLOAT/DOUBLE
  才按 `value_arg+1` 字节读取。
- `VALUE_STRING(0x17)` / `TYPE` / `FIELD` / `METHOD` / `ENUM` 的索引**无符号**；
  只有 `VALUE_BYTE/SHORT/INT/LONG` 有符号。用 `signed=True` 读 String 索引会得到负数 → 越界。

### 坑 3 · 指令必须按长度表走
不能靠扫 `0x1A` 字节猜 `const-string`（立即数里也会出现 0x1A）。
必须用 opcode → 长度表逐条推进。

### 🔴 语义映射：看构造参数，不看常量顺序
想还原 `枚举常量 → 它绑定的 id/资源`，正确做法是：
**按 `sput <常量名>` 回看它前面压栈的那一串参数**。

**不要**把 `<clinit>` 里字符串按出现次序硬配 —— 那只是**入栈顺序**，不是字段映射。

> 案例：曾按相邻顺序硬配「中文名 ↔ 音色 id」，把两个男声推成了
> "柔美女声 / 高冷御姐"。正确做法（`sput` 前回看参数）一次就对上。

---

## 5. Step 4 · 找端点

### 手段（由快到慢）
1. **raw 字节搜域名/路径片段**（`grepdex.py "api" "/v1/" "wss://"`）
2. **搜 `Uri.Builder` / `HttpUrl` / `Request.Builder` 附近的字符串**
3. **搜签名相关常量**：`X-`（自定义头前缀）、`HMAC`、`SHA256`、`nonce`、`sign`

### 🔴 但先确认"它到底走不走网络"
**"找不到 URL"极可能是功能不走网络**。判据：
- 有没有 `ConnectivityManager` / `Http` / `OkHttp` / `ContentResolver` 调用？
- **注意误判**：`registerDefaultNetworkCallback` 可能只是做"在线/离线"角标
- 数据源也可能是：**静态枚举常量**、`assets/` 文件、`ContentProvider`、`Settings`

> 案例：设置页的音色列表折腾很久找不到接口，最后发现是
> **APK 内置的静态枚举**。`grep "https?://"` 在该包里一无所获 —— 因为它根本没有网络请求。

---

## 6. Step 5 · 取凭据（五条捷径，按优先级）

### ① `SystemProperties` 反射 ⇒ 直接 `getprop`
代码里若见到：
```java
Class.forName("android.os.SystemProperties").getMethod("get", String.class, String.class)
// 调用：SystemUtils.get("sys.xxx.host", "wss://默认值")
```
⇒ **该值就是系统属性**，且**第 2 个参数就是代码内默认值**：
```bash
adb shell getprop <key>                    # 空 = 用默认值
adb shell "getprop | grep -iE '关键词'"
```
**查 host / 开关优先试这条，常常一轮就结束。**

### ② manifest meta-data
```java
appId = AppUtils.getMetaData(ctx, "com.x.y.appid")
```
```bash
aapt2 dump xmltree --file AndroidManifest.xml <apk> > m.txt
# 搜 name= 后看紧邻的 value=@0x7f1xxxxx
aapt2 dump resources <apk> | grep 0x7f1xxxxx    # 解析资源引用 → 实际值
```
⚠ 大 APK 的 xmltree 输出极长，**务必重定向到文件再搜**。

### ③ 资源字符串
字符串常量常以 `R.string.xxx` 引用，**值在 `resources.arsc`**：
```bash
aapt2 dump resources <apk> > res.txt
# 找：resource 0x7f0f0022 string/XXX  →  紧跟的 () "值"
```
🔴 **要拿权威文案必须来这里**，别用符号名推（见"陷阱"）。

### ④ `Settings.System` / `Settings.Secure`
```bash
adb shell settings get system <key>
adb shell settings list system | grep -iE '关键词'
```
写 `Settings` 的 App 很常见。**排查"当前选中/开关状态"先试这条**，
比读 `/data/data/**/shared_prefs`（需 root）现实得多。

### ⑤ 白盒 / Native 加密
若密钥由 `libaes_wb.so` 之类解出：
1. **真机执行**：交叉编译到 Android，`dlopen` + `dlsym` 调它的 decrypt
   （`clang --target=aarch64-linux-android24 --sysroot=<NDK> -pie -fPIE`，`adb push` 到
   `/data/local/tmp` 直接跑）
2. **双源交叉验证**：在 dex 里找**明文对照**（有时 App 自己会把解密结果写成常量做校验），
   **两处逐字一致才敢用**。
3. 白盒密文/IV 常以静态常量躺在 dex 里，可用 Step 3 的 `static_values` 直接读出。

---

## 7. Step 6 · 还原请求构造

要还原四件事：

### ① URL 与 query 参数
找构造 query 的方法（常叫 `buildUrl` / `queryString` / `getParams`）。
**逐字段记录**：字段名、来源（常量 / 入参 / 系统信息）、是否必需。
⚠ 注意**固定附加项**（如某个 `&enable_xxx=1` 是硬编码拼上的，不看代码根本猜不到）。

### ② body 结构
找 `JSONObject.put(...)` 序列，**按调用顺序还原字段名**。

### ③ 鉴权头与签名算法
```java
buf = method + "\n" + path + "\n" + query + "\n" + appid + "\n" + ts + "\n"
    + "x-xxx-app-id:" + appid + "\nx-xxx-timestamp:" + ts + "\nx-xxx-nonce:" + nonce
sig = Base64(HMAC-SHA256(appkey, buf))
```
🔴 **签名串的拼接方式（换行符、字段顺序）必须逐字照抄**，差一个字符就是 401。
🔴 **时间戳精度要一致**（秒 vs 毫秒混用会被拒）。

### ④ 参数的"位置"
**同一个语义的参数可能在不同位置**：有的在 query、有的在 header、有的是 body 字段。
**位置错了不报错，只会被忽略**。

> 案例：`engineid` 只在 **URL query** 生效；body 里同名的 `ent`/`engine_id`
> 实测**改不动引擎**。

---

## 8. Step 7 · 验证（这份最值钱）

### 🔴 核心方法：md5 对照
**用一个已知有效的值当 baseline，逐个改动，比对输出 md5。**

```python
tasks = [(engine, vcn) for engine in ENGINES for vcn in VCNS]
with cf.ThreadPoolExecutor(max_workers=8) as ex:
    for engine, vcn, ok, n, md5, err in ex.map(probe, tasks):
        if ok:
            print("%-34s %-24s len=%-6d md5=%s" % (engine, vcn, n, md5), flush=True)
```
**判据**：
- md5 **不同** ⇒ 真生效
- md5 **相同** ⇒ **被忽略 / 静默落默认**（最危险，因为"有输出、不报错"）

事后按维度分组看 md5 是否互相重复 —— **重复的那批就是"没生效"**。

### 🔴 必须做全矩阵
**不要把"某个参数生效"和"另一个参数生效"分开测** —— 它们常常是配对的。

> 案例：只在引擎 A 下枚举 id，只找到 5 个；做 `引擎 × id` 全矩阵（135 组合 / 22 秒）
> 才发现 **id 分属两个引擎**，共 14 个。方言音色更是换了引擎才从"不可达"变可用。

### 错误码也是信息
| 现象 | 含义 |
|---|---|
| `10013 not support` 类 | 服务端不认这个 id（说明引擎**已经切过去了**）|
| `10030 fail to decode` 类 | 结构对、处理失败（另一条代码路径的典型返回）|
| 有输出 + md5 同默认 | **静默落默认**，最危险 |

### ⚠️ 一个 401 不能给凭据判死刑
> 案例：`/vcns_config`(HTTP) 对某套凭据回 `401 invalid signature`，
> 但 **WS `/tts` 完全正常**。**换协议 / 换 path 再试一次**，
> 别因为一条路由的 401 就宣布凭据错误。

---

## 9. Step 8 · 取权威语义（名称、描述、枚举值）

**参数的"值"能靠 dex 还原，但"它叫什么名字""是什么意思"往往不在 dex 里。**

**优先级（高 → 低）**：
1. **设备 UI dump**（最权威、最快）
   ```bash
   adb shell am start -n <pkg>/<Activity>
   adb shell "uiautomator dump /sdcard/ui.xml"
   adb pull /sdcard/ui.xml
   # 正则提取 text="..." 与 resource-id="..."
   ```
2. **`resources.arsc`**（名称/描述/提示文案）
3. **id 前缀规律**（如 `M*`=Male、`F*`=Female —— 结构化前缀常常就是语义）
4. ~~常量推断~~ ← **最不可靠，必须标 `confirmed=false` 并用外部证据定稿**

> 案例：中文音色名一度靠 dex 常量顺序猜（错了一半），
> 最后用 **UI dump + 资源表** 一次钉死 12 个名称，再用**用户听感**反向校验
> （"M24 = 俊朗男声"吻合 → 整表可信）。

---

## 10. 陷阱清单（血泪版）

| # | 陷阱 | 后果 |
|---|---|---|
| 1 | `tts_humanoid_lam` 是 **engine_type 不是 id** | 当 id 传必然失败 |
| 2 | engine 名**去掉后缀**变化（`tts_humanoid`） | 静默落默认 |
| 3 | 参数位置错（该放 query 放进了 body） | 被静默忽略 |
| 4 | **"有输出"当成"成功"** | 结果全错但看不出来 |
| 5 | 只测一个维度 | 系统性漏掉一半 |
| 6 | **枚举名 ≠ 资源名** | 取到的文案对不上 |
| 7 | **dex 常量相邻 ≠ 字段映射** | 语义全错 |
| 8 | 结论没标适用范围 | 下次被自己误导 |
| 9 | 原生白盒的**密文模式/IV 弄错** | 解出错误的密钥 |
| 10 | 本地探测走代理 | **假 502**（`127.0.0.1` 也走代理）|
| 11 | `netstat`/`tasklist` 输出是 **cp936** | Python utf-8 解码抛异常 |
| 12 | 抓包失败就死磕抓包 | 浪费大量时间 |

---

## 11. 工具清单

| 场景 | 手段 |
|---|---|
| 取 APK | `adb shell pm path <pkg>` + `adb pull` |
| 读系统属性 | `adb shell getprop <key>` |
| 读业务状态 | `adb shell settings get system <key>` |
| **抓 UI 文案** | `adb shell uiautomator dump` + pull |
| 取资源文案 | `aapt2 dump resources <apk>` |
| 取 manifest 键 | `aapt2 dump xmltree --file AndroidManifest.xml <apk>` |
| **dex 快速定位** | 先 raw 字节搜（明文 MUTF-8）锁定 dex |
| dex 解析 | `scripts/dexdump.py` 系列 |
| 矩阵验证 | `scripts/enum_matrix.py` |
| 环境提醒 | 本机 Bash 常无 `ls/grep/head/sed` → **一律用 python 跑内联脚本** |

---

## 12. 案例回放：vivo TTS（完整时间线）

| 阶段 | 做法 | 结果 |
|---|---|---|
| 首次（09-09） | 抓包 → 全失败（无 root + 系统应用） | 转静态分析 |
| | 从 assets `vcns_config.json` 拿到 11 款音色 | 打通基础链路 |
| | 只试了 `long_audio_synthesis_screen` 一个引擎 | **漏掉全部新音色** |
| 突破（09-16） | `getprop` 查到 host 未设置 → 用代码内默认值 | 确认 host |
| | dump `SpeechGptParams` 拿到 `engine_type` 与凭据来源 | 拿到 appId |
| | 真机跑白盒 `.so` + dex 明文对照 | **双源确认 appKey** |
| | 做 `引擎 × id` 全矩阵 | 发现音色**分属两个引擎** |
| 补全（09-17） | 解析设置页 → 发现音色表是**内置枚举**非网络 | 拿到权威名称 |
| | 用 `uiautomator dump` 读屏幕 + `resources.arsc` 取文案 | 12 款名称钉死 |
| | 方言重测（换引擎） | 从"不可达"变可用 |

**轨迹总结**：
**抓包失败 → 静态定位 → 取 host/凭据 → 矩阵验证 → 取语义 → 回写结论**。
每一步都靠"**有对照物的实测**"推进，而不是靠猜。

---

## 13. 完工检查清单

- [ ] 端点（含完整 path + 必需 query 参数）
- [ ] 凭据及其**来源**（manifest 键名 / 资源 id / 白盒密文位置 / getprop key）
- [ ] 每个参数的**确切位置**（query / header / body）与是否必需
- [ ] 签名算法（含 buf 拼接细节、时间戳精度）
- [ ] 可用取值枚举，**每个都有 md5 对照**
- [ ] 关键约束写成一句人话（如"X 与 Y 必须配对"）
- [ ] 权威语义（名称/描述）来源已注明
- [ ] **仍未解项**列出，并写清"已试过哪些组合"
- [ ] 一个可复现的独立脚本 + 产物
- [ ] **把被推翻的旧结论回写进项目记忆**（否则下次又被误导）
