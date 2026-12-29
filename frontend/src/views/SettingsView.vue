<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">设置</div>
        <div class="page-sub">下载参数、Cookie 与系统偏好 · 变更会写入操作日志</div>
      </div>
      <div class="row">
        <span class="badge" :class="auth.isAdmin ? 'badge-success' : 'badge-warning'">{{ auth.isAdmin ? '管理员可修改全局设置' : '普通用户仅可配置个人 Cookie' }}</span>
      </div>
    </div>

    <div v-if="loading" class="card"><div class="loading-block"><span class="spinner"></span>加载设置中...</div></div>
    <div v-else-if="errorMsg" class="card"><div class="alert alert-danger">{{ errorMsg }}</div></div>
    <template v-else>
      <!-- 下载设置 -->
      <div class="card">
        <div class="card-title">下载设置 <span class="card-sub">保存后立即生效</span></div>
        <form @submit.prevent="saveGlobal" novalidate>
          <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px">
            <div class="field">
              <label>下载根目录<span class="req">*</span></label>
              <input class="input" v-model.trim="form.download_root" :disabled="!auth.isAdmin" placeholder="例如 C:\\LinkHub\\downloads" />
              <span class="field-hint">目录必须已存在且可写；所有文件下载到该目录内（禁止路径穿越）</span>
            </div>
            <div class="field">
              <label>最大并发任务数<span class="req">*</span></label>
              <input class="input" type="number" min="1" max="10" v-model.number="form.max_concurrent" :disabled="!auth.isAdmin" />
              <span class="field-hint">同时下载的任务数量（1-10，默认 2）</span>
            </div>
            <div class="field">
              <label>每任务限速（KB/s）</label>
              <input class="input" type="number" min="0" v-model.number="form.speed_limit_per_task" :disabled="!auth.isAdmin" />
              <span class="field-hint">0 表示不限速</span>
            </div>
            <div class="field">
              <label>记录保留天数</label>
              <input class="input" type="number" min="1" max="3650" v-model.number="form.retention_days" :disabled="!auth.isAdmin" />
              <span class="field-hint">后台每小时自动按此天数清理过期终态任务、关联文件库记录与磁盘文件、夸克遗留临时目录及 .part 临时文件；也可点击下方按钮立即清理</span>
            </div>
          </div>
          <div class="row-between" style="margin-top: 6px">
            <span class="dim">磁盘剩余：{{ fmtBytes(cfg.disk_free || 0) }}</span>
            <button class="btn btn-primary" type="submit" :disabled="saving || !auth.isAdmin">
              <span v-if="saving" class="spinner"></span>保存下载设置
            </button>
          </div>
          <div class="row-between" style="margin-top: 12px; padding-top: 12px; border-top: 1px dashed var(--c-border)">
            <span class="field-hint" style="margin: 0">
              清理说明：按当前保存的保留天数清理<strong>已完成 / 失败 / 已取消</strong>且创建时间早于阈值的任务记录，<strong>同时删除</strong>其文件库记录与磁盘文件、清理夸克任务遗留的临时转存目录、超过 24 小时未完成的 <code>.part</code> 临时文件等；后台每小时自动执行一次，仅超级管理员可手动触发，清理动作写入操作日志。
            </span>
            <button class="btn btn-danger-ghost" type="button" :disabled="purging || !auth.isAdmin" @click="purgeExpired">
              <span v-if="purging" class="spinner"></span>{{ purging ? '清理中...' : '清理过期任务记录' }}
            </button>
          </div>
        </form>
      </div>

      <!-- Cookie 设置 -->
      <div class="card">
        <div class="card-title">Cookie 设置 <span class="card-sub">加密存储（Fernet）· 界面脱敏展示 · 不写入日志</span></div>
        <div class="alert alert-info" style="margin-bottom: 12px">
          B站 Cookie 用于访问需要登录才能看到的清晰度/字幕；夸克 Cookie 用于解析分享文件列表；抖音 Cookie 为可选项（分享页触发风控校验或需登录查看的作品时提高成功率）；视频号 Cookie 为腾讯元宝登录 Cookie（解析微信视频号分享链接/取直链必需）。个人 Cookie 仅对当前登录用户生效，服务端加密保存；<b>未配置个人 Cookie 时，若管理员开启了平台共享 Cookie，默认使用管理员共享的对应平台 Cookie</b>（个人 Cookie 永远优先）。本系统不绕过 DRM 与会员限制。
        </div>

        <!-- B站 -->
        <div class="pcard" style="margin-bottom: 12px">
          <div class="row-between">
            <div class="row">
              <b>📺 B站 Cookie</b>
              <span class="badge" :class="cfg.has_bili_cookie ? 'badge-success' : 'badge-muted'">{{ cfg.has_bili_cookie ? '已配置' : '未配置' }}</span>
            </div>
            <button v-if="cfg.has_bili_cookie" class="btn btn-xs btn-danger-ghost" :disabled="clearing === 'bili'" @click="clear('bili')">
              {{ clearing === 'bili' ? '清除中...' : '清除' }}
            </button>
          </div>
          <div v-if="cfg.has_bili_cookie" class="row" style="gap: 8px">
            <span class="dim">当前已保存（脱敏）：</span>
            <code class="mono" style="word-break: break-all">{{ cfg.bili_cookie_masked }}</code>
          </div>
          <div class="field" style="margin-bottom: 8px">
            <label>更新 Cookie（粘贴浏览器 Cookie 字符串，留空表示不修改）</label>
            <textarea class="textarea" rows="3" v-model.trim="form.bili_cookie" placeholder="SESSDATA=...; bili_jct=...; DedeUserID=..."></textarea>
            <span class="field-hint">保存后立即加密，接口只返回脱敏值</span>
          </div>

          <!-- B站 Cookie 获取简易教程 -->
          <details class="cookie-guide">
            <summary>如何获取 B站 Cookie？（简易教程）</summary>
            <ol class="guide-steps">
              <li>使用电脑浏览器（Chrome / Edge）打开 <b>bilibili.com</b>，先登录你自己的 B站账号。</li>
              <li>按 <kbd>F12</kbd> 打开开发者工具，切换到上方 <b>Network（网络）</b> 面板。</li>
              <li>在地址栏访问任意视频页（如 <code>https://www.bilibili.com</code>），或按 <kbd>F5</kbd> 刷新页面。</li>
              <li>在 Network 列表任意一条请求上右键 → <b>Copy（复制）</b> → <b>Copy as cURL (bash)</b>。</li>
              <li>把复制内容粘贴到记事本，找到 <code>-H 'cookie: ...'</code> 这一段，复制引号内 <code>cookie:</code> 后面的整串内容。</li>
              <li>粘贴到上方输入框并点击「保存 B站 Cookie」。保存后输入框会清空、界面只显示脱敏值，属正常现象。</li>
            </ol>
            <p class="guide-tip">
              只需要包含 <code>SESSDATA</code>、<code>bili_jct</code>、<code>DedeUserID</code> 即可（格式形如：
              <code>SESSDATA=xxx; bili_jct=yyy; DedeUserID=123456</code>）。Cookie 相当于登录凭证，请勿分享给他人；
              本系统仅加密保存并在下载时附带，不写入日志。Cookie 过期或退出登录后需重新获取。
            </p>
            <p class="guide-tip">
              常见问题：① 找不到 cookie 请求头 → 先确认已登录再刷新页面；② 仍提示未登录 → 重新获取并覆盖保存；
              ③ B站 Cookie 仅影响登录可见清晰度/字幕，不绕过大会员与 DRM。
            </p>
          </details>
          <button class="btn btn-sm btn-primary" :disabled="savingCookie || !form.bili_cookie" @click="saveCookie('bili')">
            <span v-if="savingCookie === 'bili'" class="spinner"></span>保存 B站 Cookie
          </button>
        </div>

        <!-- 夸克 -->
        <div class="pcard">
          <div class="row-between">
            <div class="row">
              <b>☁️ 夸克 Cookie</b>
              <span class="badge" :class="cfg.has_quark_cookie ? 'badge-success' : 'badge-muted'">{{ cfg.has_quark_cookie ? '已配置' : '未配置' }}</span>
            </div>
            <button v-if="cfg.has_quark_cookie" class="btn btn-xs btn-danger-ghost" :disabled="clearing === 'quark'" @click="clear('quark')">
              {{ clearing === 'quark' ? '清除中...' : '清除' }}
            </button>
          </div>
          <div v-if="cfg.has_quark_cookie" class="row" style="gap: 8px">
            <span class="dim">当前已保存（脱敏）：</span>
            <code class="mono" style="word-break: break-all">{{ cfg.quark_cookie_masked }}</code>
          </div>
          <div class="field" style="margin-bottom: 8px">
            <label>更新 Cookie（留空表示不修改）</label>
            <textarea class="textarea" rows="3" v-model.trim="form.quark_cookie" placeholder="__pus=...; __puus=..."></textarea>
            <span class="field-hint">夸克接口可能变动或触发验证码，失效时会返回明确错误</span>
          </div>

          <!-- 夸克 Cookie 获取简易教程 -->
          <details class="cookie-guide">
            <summary>如何获取夸克网盘 Cookie？（简易教程）</summary>
            <ol class="guide-steps">
              <li>使用电脑浏览器打开 <b>pan.quark.cn</b>，登录你的夸克账号（建议先完成手机号验证）。</li>
              <li>按 <kbd>F12</kbd> 打开开发者工具 → 切换到 <b>Network（网络）</b> 面板 → 刷新页面。</li>
              <li>在请求列表中找到发往 <code>drive-pc.quark.cn</code> 或 <code>pan.quark.cn</code> 的请求，点击查看 <b>Request Headers（请求标头）</b>。</li>
              <li>复制其中 <code>cookie:</code> 后的整串内容（通常以 <code>__pus=</code>、<code>__puus=</code> 开头）。</li>
              <li>粘贴到上方输入框并点击「保存夸克 Cookie」。</li>
            </ol>
            <p class="guide-tip">
              说明：夸克分享接口可能变动或触发验证码。若解析返回「接口变化 / 需要重新登录」等明确错误，请重新获取 Cookie；
              若仍失败则可能是夸克接口已调整，属已知限制，不会伪造成功。
            </p>
          </details>
          <button class="btn btn-sm btn-primary" :disabled="savingCookie || !form.quark_cookie" @click="saveCookie('quark')">
            <span v-if="savingCookie === 'quark'" class="spinner"></span>保存夸克 Cookie
          </button>
        </div>

        <!-- 抖音 -->
        <div class="pcard">
          <div class="row-between">
            <div class="row">
              <b>🎵 抖音 Cookie（可选）</b>
              <span class="badge" :class="cfg.has_douyin_cookie ? 'badge-success' : 'badge-muted'">{{ cfg.has_douyin_cookie ? '已配置' : '未配置（匿名解析通常可用）' }}</span>
            </div>
            <button v-if="cfg.has_douyin_cookie" class="btn btn-xs btn-danger-ghost" :disabled="clearing === 'douyin'" @click="clear('douyin')">
              {{ clearing === 'douyin' ? '清除中...' : '清除' }}
            </button>
          </div>
          <div v-if="cfg.has_douyin_cookie" class="row" style="gap: 8px">
            <span class="dim">当前已保存（脱敏）：</span>
            <code class="mono" style="word-break: break-all">{{ cfg.douyin_cookie_masked }}</code>
          </div>
          <div class="field" style="margin-bottom: 8px">
            <label>更新 Cookie（留空表示不修改）</label>
            <textarea class="textarea" rows="3" v-model.trim="form.douyin_cookie" placeholder="ttwid=...; __ac_nonce=...; s_v_web_id=..."></textarea>
            <span class="field-hint">抖音解析默认无需登录：通过移动端分享页公开数据解析标题/清晰度/图集。配置 Cookie 仅在分享页触发风控校验或作品需登录可见时提高成功率；Cookie 失效会返回明确错误，不会伪造成功</span>
          </div>

          <!-- 抖音 Cookie 获取简易教程 -->
          <details class="cookie-guide">
            <summary>如何获取抖音 Cookie？（可选，简易教程）</summary>
            <ol class="guide-steps">
              <li>使用电脑浏览器（Chrome / Edge）打开 <b>www.douyin.com</b>（无需登录也可，登录后更稳定）。</li>
              <li>按 <kbd>F12</kbd> 打开开发者工具，切换到 <b>Network（网络）</b> 面板并刷新页面。</li>
              <li>在请求列表任意一条发往 <code>douyin.com</code> 的请求上右键 → <b>Copy</b> → <b>Copy as cURL (bash)</b>。</li>
              <li>把复制内容粘贴到记事本，找到 <code>-H 'cookie: ...'</code> 这一段，复制引号内 <code>cookie:</code> 后面的整串内容（通常含 <code>ttwid=</code>、<code>__ac_nonce=</code>、<code>s_v_web_id=</code> 等）。</li>
              <li>粘贴到上方输入框并点击「保存抖音 Cookie」。</li>
            </ol>
            <p class="guide-tip">
              说明：抖音分享页在高频请求时可能返回风控验证页（错误码 <code>blocked</code>）。系统遇到验证页时会先访问抖音首页暖身（自动获取 <code>ttwid</code> / <code>__ac_nonce</code>）后重试一次；
              若仍失败，请稍后再试或配置自己的抖音 Cookie。Cookie 相当于登录凭证，请勿分享给他人；本系统仅加密保存并在请求时附带，不写入日志。
            </p>
          </details>
          <button class="btn btn-sm btn-primary" :disabled="savingCookie || !form.douyin_cookie" @click="saveCookie('douyin')">
            <span v-if="savingCookie === 'douyin'" class="spinner"></span>保存抖音 Cookie
          </button>
        </div>

        <!-- 视频号（腾讯元宝） -->
        <div class="pcard">
          <div class="row-between">
            <div class="row">
              <b>📹 视频号 Cookie（腾讯元宝）</b>
              <span class="badge" :class="cfg.has_wechat_cookie ? 'badge-success' : 'badge-muted'">{{ cfg.has_wechat_cookie ? '已配置' : '未配置' }}</span>
            </div>
            <button v-if="cfg.has_wechat_cookie" class="btn btn-xs btn-danger-ghost" :disabled="clearing === 'wechat'" @click="clear('wechat')">
              {{ clearing === 'wechat' ? '清除中...' : '清除' }}
            </button>
          </div>
          <div v-if="cfg.has_wechat_cookie" class="row" style="gap: 8px">
            <span class="dim">当前已保存（脱敏）：</span>
            <code class="mono" style="word-break: break-all">{{ cfg.wechat_cookie_masked }}</code>
          </div>
          <div class="field" style="margin-bottom: 8px">
            <label>更新 Cookie（留空表示不修改）</label>
            <textarea class="textarea" rows="3" v-model.trim="form.wechat_cookie" placeholder="粘贴 yuanbao.tencent.com 登录后的 Cookie（如 hy_user=...; hy_token=...; ...）"></textarea>
            <span class="field-hint">视频号解析使用腾讯元宝（yuanbao.tencent.com）的登录 Cookie 换取公开分享视频的预览参数；仅支持「分享→复制链接」得到的公开分享链接（https://weixin.qq.com/sph/...），不支持主页批量、合集、直播、私密视频。Cookie 缺失或失效时会返回明确错误</span>
          </div>

          <!-- 视频号 Cookie 获取简易教程 -->
          <details class="cookie-guide">
            <summary>如何获取视频号 Cookie？（腾讯元宝登录 Cookie，简易教程）</summary>
            <ol class="guide-steps">
              <li>使用电脑浏览器（Chrome / Edge）打开 <b>https://yuanbao.tencent.com/</b>，使用微信扫码登录。</li>
              <li>按 <kbd>F12</kbd> 打开开发者工具，切换到 <b>Network（网络）</b> 面板并刷新页面。</li>
              <li>在请求列表任意一条发往 <code>yuanbao.tencent.com</code> 的请求上右键 → <b>Copy</b> → <b>Copy as cURL (bash)</b>。</li>
              <li>把复制内容粘贴到记事本，找到 <code>-H 'cookie: ...'</code>（或 <code>-b '...'</code>）这一段，复制引号内 <code>cookie:</code> 后面的整串内容。</li>
              <li>粘贴到上方输入框并点击「保存视频号 Cookie」。该 Cookie 按当前账号加密保存，仅本人解析/下载任务使用。</li>
            </ol>
            <p class="guide-tip">
              说明：视频号公开分享链接形如 <code>https://weixin.qq.com/sph/xxxx</code>（可夹在分享文案中，系统会自动提取第一个合法链接）。
              本系统只做纯 HTTP 接口解析与流式下载，不依赖本机微信客户端、系统代理、根证书或外部程序；视频直链有时效，任务开始下载时会重新解析获取最新直链。
              Cookie 相当于登录凭证，请勿分享给他人；本系统仅加密保存并在请求时附带，不写入日志、不回显明文。
            </p>
          </details>
          <button class="btn btn-sm btn-primary" :disabled="savingCookie || !form.wechat_cookie" @click="saveCookie('wechat')">
            <span v-if="savingCookie === 'wechat'" class="spinner"></span>保存视频号 Cookie
          </button>
        </div>
      </div>

      <!-- 平台共享 Cookie（让未配置 Cookie 的其他用户也能直接用链接下载） -->
      <div class="card">
        <div class="card-title">
          平台共享 Cookie
          <span class="card-sub">管理员可为 B站 / 夸克 / 抖音 / 视频号 分别配置共享 Cookie 并逐平台开关；普通用户未配置个人 Cookie 时默认使用已共享的平台 Cookie</span>
        </div>
        <div class="alert alert-warning" style="margin-bottom: 12px">
          当前你的有效 Cookie 来源：B站 <b>{{ cookieSourceLabel(cfg.effective_bili_cookie_source) }}</b> · 夸克 <b>{{ cookieSourceLabel(cfg.effective_quark_cookie_source) }}</b> · 抖音 <b>{{ cookieSourceLabel(cfg.effective_douyin_cookie_source) }}</b> · 视频号 <b>{{ cookieSourceLabel(cfg.effective_wechat_cookie_source) }}</b>。
          规则：<b>个人 Cookie 永远优先</b>；普通用户未配置个人 Cookie 时，默认使用管理员配置且勾选「共享给全部用户」的平台 Cookie；管理员关闭总开关或某平台共享后，该平台立即不再向普通用户生效（不影响用户已保存的个人 Cookie）。
        </div>
        <div class="row" style="gap: 10px; margin-bottom: 12px; align-items: center; flex-wrap: wrap">
          <span class="badge" :class="cfg.share_platform_cookies ? 'badge-success' : 'badge-muted'">
            总开关：{{ cfg.share_platform_cookies ? '共享已开启' : '共享未开启' }}
          </span>
          <span v-for="k in SHARED_KINDS" :key="k.id" class="badge" :class="shareKindOn(k.id) ? 'badge-success' : 'badge-muted'">
            {{ k.name }}共享：{{ !cfg['has_' + k.id + '_cookie_shared'] ? '未配置' : shareKindOn(k.id) ? '共享中' : '不共享' }}
          </span>
          <label class="row" style="gap: 6px; margin-left: auto; cursor: pointer" :class="{ dim: !auth.isAdmin }">
            <input type="checkbox" :checked="!!cfg.share_platform_cookies" :disabled="!auth.isAdmin || savingShared" @change="toggleShared($event.target.checked)" />
            <span>允许普通用户使用平台共享 Cookie（总开关）</span>
          </label>
        </div>
        <template v-if="auth.isAdmin">
          <div class="row" style="gap: 8px; margin-bottom: 10px; align-items: center; flex-wrap: wrap">
            <button class="btn btn-sm" :disabled="savingShared" @click="mirrorAdminCookies">
              <span v-if="savingShared === 'mirror'" class="spinner"></span>一键把管理员的个人 Cookie 复制为平台共享
            </button>
            <span class="dim" style="font-size: 12px">适用于管理员已配置个人 Cookie 的场景：服务端把管理员本人的个人 Cookie 解密后重新加密写入共享，并自动勾选对应平台「共享给全部用户」（未配置个人 Cookie 的平台保持未配置）。</span>
          </div>
          <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px">
            <div v-for="k in SHARED_KINDS" :key="k.id" class="pcard">
              <div class="row-between">
                <b>{{ k.icon }} {{ k.name }}共享 Cookie</b>
                <span class="badge" :class="cfg['has_' + k.id + '_cookie_shared'] ? 'badge-success' : 'badge-muted'">{{ cfg['has_' + k.id + '_cookie_shared'] ? '已配置' : '未配置' }}</span>
              </div>
              <label class="row" style="gap: 6px; margin: 8px 0; cursor: pointer">
                <input
                  type="checkbox"
                  :checked="shareKindOn(k.id)"
                  :disabled="savingShared || !cfg['has_' + k.id + '_cookie_shared']"
                  @change="toggleShareKind(k.id, $event.target.checked)"
                />
                <span>共享给全部用户（普通用户未配置个人 Cookie 时默认使用）</span>
              </label>
              <code v-if="cfg['has_' + k.id + '_cookie_shared']" class="mono" style="word-break: break-all; display: block; margin: 6px 0">{{ cfg[k.id + '_cookie_shared_masked'] }}</code>
              <textarea class="textarea" rows="2" v-model.trim="form[k.id + '_cookie_shared']" :placeholder="k.placeholder"></textarea>
              <div class="row" style="gap: 8px; margin-top: 8px">
                <button class="btn btn-sm btn-primary" :disabled="savingShared || !form[k.id + '_cookie_shared']" @click="saveShared(k.id)">
                  <span v-if="savingShared === k.id" class="spinner"></span>保存 {{ k.name }}共享 Cookie
                </button>
                <button v-if="cfg['has_' + k.id + '_cookie_shared']" class="btn btn-sm btn-danger-ghost" :disabled="savingShared" @click="clearShared(k.id)">清除共享</button>
              </div>
            </div>
          </div>
          <div class="dim" style="font-size: 12px; margin-top: 10px">
            保存共享 Cookie 后请勾选「共享给全部用户」；管理员本人未配置个人 Cookie 时也可直接使用自己配置的共享 Cookie 进行测试。共享 Cookie 通过 Fernet 加密存储，接口仅返回脱敏片段，不写入日志。
          </div>
        </template>
        <div v-else class="dim" style="font-size: 12px">平台共享 Cookie 由超级管理员在设置页配置与开关；如无法解析/下载，请先在「Cookie 设置」中配置你自己的 Cookie。</div>
      </div>

      <!-- 依赖环境 -->
      <div class="card">
        <div class="card-title">运行环境检查</div>
        <div class="row" style="gap: 10px">
          <span class="badge" :class="env.ytdlp ? 'badge-success' : 'badge-danger'">yt-dlp {{ env.ytdlp ? '已就绪' : '未安装' }}</span>
          <span class="badge" :class="env.aria2 ? 'badge-success' : 'badge-danger'">aria2 {{ env.aria2 ? '已就绪' : '未安装' }}</span>
          <span class="badge" :class="env.ffmpeg ? 'badge-success' : 'badge-warning'">ffmpeg {{ env.ffmpeg ? '已就绪' : '未安装（B站高清合并/音频转码受限）' }}</span>
        </div>
        <div class="dim" style="margin-top: 8px">
          aria2 以 JSON-RPC 方式运行在 127.0.0.1:6800（仅本机回环监听，禁止外部访问）；yt-dlp 通过参数数组调用，不经过 shell。
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { reactive, ref, onMounted } from 'vue'
import { useToastStore } from '../stores/toast'
import { useConfirmStore } from '../stores/confirm'
import { useAuthStore } from '../stores/auth'
import { getSettings, updateSettings, clearCookie, getEnv, purgeExpiredTasks } from '../api'
import { fmtBytes } from '../utils/format'

const toast = useToastStore()
const confirm = useConfirmStore()
const auth = useAuthStore()

const loading = ref(true)
const errorMsg = ref('')
const saving = ref(false)
const purging = ref(false)
const savingCookie = ref('')
const savingShared = ref('')
const clearing = ref('')
const cfg = ref({})
const env = reactive({ ytdlp: false, aria2: false, ffmpeg: false })

const form = reactive({
  download_root: '',
  max_concurrent: 2,
  speed_limit_per_task: 0,
  retention_days: 30,
  bili_cookie: '',
  quark_cookie: '',
  douyin_cookie: '',
  wechat_cookie: '',
  bili_cookie_shared: '',
  quark_cookie_shared: '',
  douyin_cookie_shared: '',
  wechat_cookie_shared: '',
})

const COOKIE_KIND_NAME = { bili: 'B站', quark: '夸克', douyin: '抖音', wechat: '视频号' }
const SHARED_KINDS = [
  { id: 'bili', name: 'B站', icon: '📺', placeholder: '粘贴 B站 Cookie（留空表示不修改）' },
  { id: 'quark', name: '夸克', icon: '☁️', placeholder: '粘贴夸克 Cookie（留空表示不修改）' },
  { id: 'douyin', name: '抖音', icon: '🎵', placeholder: '粘贴抖音 Cookie（可选，留空表示不修改）' },
  { id: 'wechat', name: '视频号', icon: '📹', placeholder: '粘贴腾讯元宝登录 Cookie（如 hy_user=...; hy_token=...）' },
]

function shareKindOn(kind) {
  if (!cfg.value.share_platform_cookies) return false
  return !!(cfg.value.share_cookie_kinds && cfg.value.share_cookie_kinds[kind])
}

function cookieSourceLabel(src) {
  return src === 'user' ? '个人 Cookie' : src === 'shared' ? '平台共享 Cookie' : '未配置'
}

async function load() {
  loading.value = true
  errorMsg.value = ''
  try {
    const d = await getSettings()
    cfg.value = d
    form.download_root = d.download_root || ''
    form.max_concurrent = d.max_concurrent ?? 2
    form.speed_limit_per_task = d.speed_limit_per_task ?? 0
    form.retention_days = d.retention_days ?? 30
    form.bili_cookie = ''
    form.quark_cookie = ''
    form.douyin_cookie = ''
    form.wechat_cookie = ''
    form.bili_cookie_shared = ''
    form.quark_cookie_shared = ''
    form.douyin_cookie_shared = ''
    form.wechat_cookie_shared = ''
  } catch (e) {
    errorMsg.value = e.message || '加载设置失败'
  } finally {
    loading.value = false
  }
}

async function saveShared(kind) {
  if (!auth.isAdmin || savingShared.value) return
  const val = form[`${kind}_cookie_shared`]
  if (!val) {
    toast.warn('请粘贴 Cookie 内容')
    return
  }
  savingShared.value = kind
  try {
    // 保存共享 Cookie 时，若总开关未开则一并打开总开关与该平台共享开关（管理员预期「保存即可共享」）
    const payload = { [`${kind}_cookie_shared`]: val }
    if (!cfg.value.share_platform_cookies) payload.share_platform_cookies = true
    if (!shareKindOn(kind)) payload.share_cookie_kinds = { ...(cfg.value.share_cookie_kinds || {}), [kind]: true }
    await updateSettings(payload)
    toast.ok(`${COOKIE_KIND_NAME[kind] || kind}共享 Cookie 已加密保存`)
    await load()
  } catch (e) {
    toast.err(e.message || '保存失败')
  } finally {
    savingShared.value = ''
  }
}

async function toggleShareKind(kind, checked) {
  if (!auth.isAdmin || savingShared.value) return
  if (checked && !cfg.value[`has_${kind}_cookie_shared`]) {
    toast.warn(`请先保存 ${COOKIE_KIND_NAME[kind] || kind}共享 Cookie`)
    return
  }
  savingShared.value = 'kind:' + kind
  try {
    const payload = { share_cookie_kinds: { ...(cfg.value.share_cookie_kinds || {}), [kind]: !!checked } }
    if (checked && !cfg.value.share_platform_cookies) payload.share_platform_cookies = true
    await updateSettings(payload)
    toast.ok(checked ? `已开启 ${COOKIE_KIND_NAME[kind] || kind}共享：未配置个人 Cookie 的用户默认使用` : `已关闭 ${COOKIE_KIND_NAME[kind] || kind}共享`)
    await load()
  } catch (e) {
    toast.err(e.message || '保存失败')
    await load()
  } finally {
    savingShared.value = ''
  }
}

async function clearShared(kind) {
  if (!auth.isAdmin || savingShared.value) return
  const name = COOKIE_KIND_NAME[kind] || kind
  const yes = await confirm.ask({
    title: `清除 ${name} 共享 Cookie`,
    message: `确定清除平台共享的 ${name} 共享 Cookie？清除后普通用户无法再回退使用平台共享 ${name} Cookie（个人 Cookie 不受影响）。`,
    confirmText: '清除',
    danger: true,
  })
  if (!yes) return
  savingShared.value = 'clear:' + kind
  try {
    await updateSettings({ clear_cookie_shared: [kind] })
    toast.ok(`${name}共享 Cookie 已清除`)
    await load()
  } catch (e) {
    toast.err(e.message || '清除失败')
  } finally {
    savingShared.value = ''
  }
}

async function mirrorAdminCookies() {
  if (!auth.isAdmin || savingShared.value) return
  const yes = await confirm.ask({
    title: '复制管理员个人 Cookie 为平台共享',
    message: '将把你（超级管理员）当前已配置的个人 Cookie（B站/夸克/抖音/视频号）复制为平台共享 Cookie，并自动开启对应平台「共享给全部用户」。未配置个人 Cookie 的平台不会被修改。是否继续？',
    confirmText: '复制并共享',
  })
  if (!yes) return
  savingShared.value = 'mirror'
  try {
    await updateSettings({ mirror_admin_cookie_to_shared: true })
    toast.ok('已将管理员的个人 Cookie 复制为平台共享（已配置的平台）')
    await load()
  } catch (e) {
    toast.err(e.message || '复制失败')
  } finally {
    savingShared.value = ''
  }
}

async function toggleShared(checked) {
  if (!auth.isAdmin || savingShared.value) return
  savingShared.value = 'toggle'
  try {
    await updateSettings({ share_platform_cookies: !!checked })
    toast.ok(checked ? '已开启平台共享 Cookie：未配置个人 Cookie 的用户也可直接解析/下载' : '已关闭平台共享 Cookie')
    await load()
  } catch (e) {
    toast.err(e.message || '保存失败')
    await load()
  } finally {
    savingShared.value = ''
  }
}

async function saveGlobal() {
  if (!form.download_root) {
    toast.warn('下载根目录不能为空')
    return
  }
  if (!form.max_concurrent || form.max_concurrent < 1 || form.max_concurrent > 10) {
    toast.warn('最大并发数需在 1-10 之间')
    return
  }
  if ((form.speed_limit_per_task ?? 0) < 0) {
    toast.warn('限速不能为负数（0 表示不限速）')
    return
  }
  if (!form.retention_days || form.retention_days < 1 || form.retention_days > 3650) {
    toast.warn('记录保留天数需在 1-3650 之间')
    return
  }
  if (saving.value) return
  saving.value = true
  try {
    await updateSettings({
      download_root: form.download_root,
      max_concurrent: form.max_concurrent,
      speed_limit_per_task: form.speed_limit_per_task || 0,
      retention_days: form.retention_days || 30,
    })
    toast.ok('下载设置已保存')
    await load()
  } catch (e) {
    toast.err(e.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function purgeExpired() {
  if (purging.value || !auth.isAdmin) return
  const days = form.retention_days || 30
  const yes = await confirm.ask({
    title: '清理过期任务记录',
    message: `将清理「已完成 / 失败 / 已取消」且创建时间早于 ${days} 天前的任务记录，并同时删除其文件库记录与磁盘文件、清理夸克遗留临时目录与超过 24 小时的 .part 临时文件。此操作不可撤销，是否继续？`,
    confirmText: '确认清理',
    danger: true,
  })
  if (!yes) return
  purging.value = true
  try {
    const d = await purgeExpiredTasks(days)
    const n = d?.removed_tasks ?? 0
    const f = d?.removed_files ?? 0
    const q = d?.cleaned_temp_dirs ?? 0
    const p = d?.removed_part_files ?? 0
    const parts = [`清理任务 ${n} 条`]
    if (f) parts.push(`文件记录 ${f} 条（磁盘 ${d?.removed_disk_files ?? 0} 个）`)
    if (q) parts.push(`夸克临时目录 ${q} 个`)
    if (p) parts.push(`.part 临时文件 ${p} 个`)
    if (d?.removed_parse_records) parts.push(`陈旧解析记录 ${d.removed_parse_records} 条`)
    if (d?.removed_sessions) parts.push(`过期会话 ${d.removed_sessions} 条`)
    toast.ok(`清理完成：${parts.join('、')}`)
    await load()
  } catch (e) {
    toast.err(e.message || '清理失败')
  } finally {
    purging.value = false
  }
}

async function saveCookie(kind) {
  const val = kind === 'bili' ? form.bili_cookie : kind === 'quark' ? form.quark_cookie : kind === 'wechat' ? form.wechat_cookie : form.douyin_cookie
  if (!val) {
    toast.warn('请粘贴 Cookie 内容')
    return
  }
  if (savingCookie.value) return
  savingCookie.value = kind
  try {
    const payload = kind === 'bili' ? { bili_cookie: val } : kind === 'quark' ? { quark_cookie: val } : kind === 'wechat' ? { wechat_cookie: val } : { douyin_cookie: val }
    await updateSettings(payload)
    toast.ok(`${COOKIE_KIND_NAME[kind] || kind} Cookie 已加密保存`)
    if (kind === 'bili') form.bili_cookie = ''
    else if (kind === 'quark') form.quark_cookie = ''
    else if (kind === 'wechat') form.wechat_cookie = ''
    else form.douyin_cookie = ''
    await load()
  } catch (e) {
    toast.err(e.message || '保存 Cookie 失败')
  } finally {
    savingCookie.value = ''
  }
}

async function clear(kind) {
  const name = COOKIE_KIND_NAME[kind] || kind
  const yes = await confirm.ask({
    title: `清除 ${name} Cookie`,
    message: `确定清除当前账号保存的 ${name} Cookie？清除后需要重新配置才能访问需要登录的内容。`,
    confirmText: '清除',
    danger: true,
  })
  if (!yes) return
  clearing.value = kind
  try {
    await clearCookie(kind)
    toast.ok(`${name} Cookie 已清除`)
    await load()
  } catch (e) {
    toast.err(e.message || '清除失败')
  } finally {
    clearing.value = ''
  }
}

onMounted(() => {
  load()
  getEnv()
    .then((d) => Object.assign(env, d))
    .catch(() => {})
})
</script>

<style scoped>
.cookie-guide {
  margin: 6px 0 12px;
  padding: 10px 12px;
  background: var(--c-bg-soft);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  font-size: 13px;
}
.cookie-guide > summary {
  cursor: pointer;
  color: var(--c-primary);
  font-weight: 600;
  outline: none;
  user-select: none;
}
.cookie-guide[open] > summary {
  margin-bottom: 8px;
}
.guide-steps {
  margin: 0 0 8px 18px;
  padding: 0;
  color: var(--c-text-2);
  line-height: 1.75;
}
.guide-steps li {
  margin-bottom: 3px;
}
.guide-steps code,
.guide-tip code {
  font-family: var(--mono);
  font-size: 12px;
  background: var(--c-bg-hover);
  padding: 1px 5px;
  border-radius: 4px;
  word-break: break-all;
}
.guide-tip {
  margin: 6px 0 0;
  color: var(--c-text-3);
  line-height: 1.7;
  font-size: 12.5px;
}
kbd {
  display: inline-block;
  padding: 0 5px;
  border: 1px solid var(--c-border-strong);
  border-bottom-width: 2px;
  border-radius: 4px;
  background: var(--c-bg-elev);
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--c-text-2);
}
</style>
