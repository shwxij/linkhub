<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">解析下载</div>
        <div class="page-sub">粘贴多条文本自动提取链接，支持 B站 / 抖音 / 视频号 / 夸克网盘 / 磁力链接与 .torrent 文件</div>
      </div>
      <div class="row">
        <span class="badge" :class="env.aria2 ? 'badge-success' : 'badge-danger'">aria2 {{ env.aria2 ? '就绪' : '未安装' }}</span>
        <span class="badge" :class="env.ytdlp ? 'badge-success' : 'badge-danger'">yt-dlp {{ env.ytdlp ? '就绪' : '未安装' }}</span>
        <span class="badge" :class="env.ffmpeg ? 'badge-success' : 'badge-warning'">ffmpeg {{ env.ffmpeg ? '就绪' : '缺失' }}</span>
      </div>
    </div>

    <div v-if="!envReady" class="alert alert-warn">
      依赖检查中或缺少必要组件：请确认已安装 yt-dlp（pip install yt-dlp）与 aria2（放入 bin/aria2c.exe 或加入 PATH）。ffmpeg 缺失时 B站高清音视频合并不稳定，建议安装 ffmpeg。
    </div>

    <!-- 输入区 -->
    <div class="card">
      <div class="card-title">
        粘贴链接文本 / 上传种子
        <span class="card-sub">支持 B站（bilibili.com、b23.tv）、抖音（v.douyin.com 分享短链、douyin.com 作品页）、微信视频号（weixin.qq.com/sph/ 公开分享链接）、夸克分享（pan.quark.cn）、磁力（magnet:?xt=urn:btih:...）</span>
      </div>
      <textarea
        v-model="rawText"
        class="textarea parse-textarea"
        placeholder="在此粘贴包含链接的文本，可一次粘贴多条（每行一条或混在文字中均可自动提取）。&#10;例如：&#10;https://www.bilibili.com/video/BV1GJ411x7h7&#10;https://v.douyin.com/xxxxxxx/&#10;https://weixin.qq.com/sph/xxxxxxxx&#10;https://pan.quark.cn/s/xxxxxxxx&#10;magnet:?xt=urn:btih:dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c"
        maxlength="20000"
        @input="onRawInput"
      ></textarea>
      <div v-if="inputHint" class="alert alert-warn" style="margin-top: 8px; font-size: 12.5px">{{ inputHint }}</div>
      <div class="row-between" style="margin-top: 10px">
        <div class="row">
          <button class="btn btn-primary" :disabled="extracting || !rawText.trim()" @click="doExtract">
            <span v-if="extracting" class="spinner"></span>
            {{ extracting ? '提取中...' : '提取链接' }}
          </button>
          <button class="btn" :disabled="extracting || readingClip" @click="readClipboard" title="从系统剪贴板读取文本并自动填入">
            <span v-if="readingClip" class="spinner"></span>📋 从剪贴板识别
          </button>
          <button class="btn" :disabled="extracting || !rawText.trim()" @click="resetAll">清空</button>
          <span class="dim" :style="{ color: rawText.length > 19000 ? 'var(--c-warning)' : '' }">{{ rawText.length }} / 20000</span>
        </div>
        <label class="btn" style="margin: 0">
          📎 上传 .torrent
          <input type="file" accept=".torrent" style="display: none" :disabled="uploading" @change="onTorrentPick" />
        </label>
      </div>
      <div v-if="uploading" class="row" style="margin-top: 8px">
        <span class="spinner"></span>
        <span class="dim">正在上传并解析种子（{{ uploadPct }}%）...</span>
      </div>
      <div v-if="extractSummary" class="alert alert-info" style="margin-top: 10px">
        {{ extractSummary }}
      </div>
      <div v-if="env.ffmpeg === false" class="alert alert-warn" style="margin-top: 8px">
        提示：当前环境未检测到 ffmpeg，B站高清（视频+音频分离流）合并下载可能失败，可优先选择“仅音频”或较低清晰度。
      </div>
    </div>

    <!-- 最近解析过的链接 / 解析历史 -->
    <div v-if="recentLinks.length || historyList.length" class="card">
      <div class="row-between" style="margin-bottom: 8px">
        <div class="card-title" style="margin: 0">
          最近解析过的链接
          <span class="card-sub">仅显示本人解析记录 · 点击链接可填入输入框并重新解析</span>
        </div>
        <button class="btn btn-xs" :disabled="historyLoading" @click="loadHistory">
          <span v-if="historyLoading" class="spinner"></span>刷新历史
        </button>
      </div>
      <div class="recent-links">
        <button v-for="l in recentLinks" :key="l.url" class="link-chip" :title="l.url" @click="useRecentLink(l)">
          <span class="badge" :class="l.type === 'bilibili' || l.type === 'douyin' ? 'badge-info' : l.type === 'sph' ? 'badge-info' : l.type === 'quark' ? 'badge-success' : l.type === 'bt' ? 'badge-warning' : 'badge-muted'">
            {{ typeLabel(l.type) }}
          </span>
          <span class="ellipsis" style="max-width: 340px">{{ l.url }}</span>
          <span class="dim">{{ fmtTime(l.time, false) }}</span>
        </button>
        <div v-if="!recentLinks.length" class="dim">暂无最近解析的链接</div>
      </div>
      <details v-if="historyList.length" style="margin-top: 10px">
        <summary class="dim" style="cursor: pointer; user-select: none">查看解析历史（最近 {{ historyList.length }} 条）</summary>
        <div class="history-list">
          <div v-for="h in historyList" :key="h.id" class="history-row">
            <span class="badge badge-muted">{{ SOURCE_LABEL[h.source_type] || h.source_type }}</span>
            <span class="dim" style="white-space: nowrap">{{ fmtTime(h.time) }}</span>
            <span class="ellipsis grow" :title="h.raw_input">{{ h.raw_input || '-' }}</span>
            <span class="dim" style="white-space: nowrap">链接 {{ h.links_found }}（有效 {{ h.links_valid }}）</span>
            <button class="btn btn-xs" :disabled="!h.links?.length" @click="reuseHistory(h)">复用</button>
          </div>
        </div>
      </details>
    </div>

    <!-- 链接卡片 -->
    <div v-if="cards.length > 0">
      <div class="row-between" style="margin-bottom: 10px">
        <b>解析结果（{{ cards.length }} 张卡片）</b>
        <div class="row">
          <button class="btn btn-sm" :disabled="resolvingAll" @click="resolveAll">
            {{ resolvingAll ? '解析中...' : '全部重新解析' }}
          </button>
          <button class="btn btn-primary btn-sm" :disabled="creating || !selectedReady.length" @click="confirmAll">
            <span v-if="creating" class="spinner"></span>
            {{ creating ? '创建中...' : `确认创建任务（${selectedReady.length}）` }}
          </button>
        </div>
      </div>

      <div class="card-list">
        <div v-for="c in cards" :key="c.uid" class="pcard" :class="{ 'pcard-failed': c.state === 'error' }">
          <!-- 头部 -->
          <div class="pcard-head">
            <span class="badge" :class="typeBadge(c)">{{ typeLabel(c.type) }}</span>
            <span class="badge" :class="stateBadge(c)">{{ stateLabel(c) }}</span>
            <button class="icon-btn" style="margin-left: auto; width: 24px; height: 24px" title="移除该卡片" @click="removeCard(c)">✕</button>
          </div>

          <!-- 原始链接 -->
          <div class="pcard-url ellipsis" :title="c.url">{{ c.url }}</div>

          <!-- 不支持的类型 -->
          <template v-if="c.type === 'unknown'">
            <div class="alert alert-warn" style="font-size: 12.5px">
              不支持的链接类型：{{ c.reason || '暂仅支持 B站 / 抖音 / 视频号 / 夸克 / 磁力链接' }}。该链接不会进入任务队列。
            </div>
          </template>

          <!-- B站 -->
          <template v-else-if="c.type === 'bilibili'">
            <div v-if="c.state === 'resolving'" class="loading-block" style="padding: 18px"><span class="spinner"></span>正在解析视频信息...</div>
            <template v-else-if="c.state === 'error'">
              <div class="alert alert-danger" style="font-size: 12.5px; word-break: break-word">{{ friendlyError(c.error) }}</div>
              <div class="row">
                <button class="btn btn-sm" @click="resolveCard(c)">重试解析</button>
              </div>
            </template>
            <template v-else-if="c.data">
              <div class="bili-body">
                <img v-if="c.data.cover" :src="c.data.cover" class="bili-cover" alt="封面" referrerpolicy="no-referrer" @error="c.coverFailed = true" v-show="!c.coverFailed" />
                <div v-else class="bili-cover-ph">无封面</div>
                <div v-if="c.coverFailed" class="bili-cover-ph">封面加载失败</div>
                <div class="bili-meta">
                  <div class="bili-title" :title="c.data.title">{{ c.data.title || '未命名视频' }}</div>
                  <div class="dim">UP主：{{ c.data.uploader || '-' }} · 时长：{{ c.data.duration_str || fmtDuration(c.data.duration) }}</div>
                  <div class="dim">
                    <span v-if="c.data.has_cookie" class="badge badge-success" style="font-size: 11px">{{ c.data.cookie_source === 'shared' ? '已使用平台共享 Cookie' : '已配置 Cookie' }}</span>
                    <span v-else class="badge badge-warning" style="font-size: 11px">未配置 Cookie（仅匿名可见清晰度）</span>
                  </div>
                </div>
              </div>

              <div class="opt-group">
                <span class="opt-label">清晰度（{{ c.data.qualities?.length || 0 }} 个可用）</span>
                <div class="q-chips">
                  <button
                    v-for="q in c.data.qualities || []"
                    :key="q.id"
                    class="q-chip"
                    :class="{ selected: !c.selected.audioOnly && c.selected.qualityId === q.id }"
                    :disabled="c.selected.audioOnly || q.need_vip"
                    :title="q.need_vip ? '需要大会员，当前不支持（不绕过会员限制）' : q.note"
                    @click="c.selected.qualityId = q.id"
                  >
                    {{ q.label }}
                    <span v-if="q.need_vip" class="badge badge-warning" style="font-size: 10px; padding: 0 4px">会员</span>
                  </button>
                  <span v-if="!(c.data.qualities || []).length" class="dim">该视频未返回可用视频流（可能需登录 Cookie）</span>
                </div>
              </div>

              <div class="row" style="gap: 14px">
                <label class="checkbox">
                  <input type="checkbox" v-model="c.selected.audioOnly" @change="onAudioOnly(c)" />
                  仅音频（MP3）
                </label>
                <div v-if="c.data.subtitles && c.data.subtitles.length" class="row" style="gap: 5px">
                  <span class="opt-label">字幕：</span>
                  <select v-model="c.selected.subtitleLang" class="select input-sm" style="width: auto">
                    <option value="">不下载</option>
                    <option v-for="s in c.data.subtitles" :key="s" :value="s">{{ s }}</option>
                  </select>
                </div>
              </div>
              <div v-if="c.selected.audioOnly && !c.data.has_audio_only" class="alert alert-warn" style="font-size: 12px">
                未检测到纯音频流，将尝试转码为 MP3（依赖 ffmpeg）。
              </div>
              <div v-if="c.selected.audioOnly && env.ffmpeg === false" class="alert alert-warn" style="font-size: 12px">
                当前环境缺少 ffmpeg，仅音频将直接下载原始音频流（通常为 m4a），不做 MP3 转码。
              </div>
            </template>
          </template>

          <!-- 抖音 -->
          <template v-else-if="c.type === 'douyin'">
            <div v-if="c.state === 'resolving'" class="loading-block" style="padding: 18px"><span class="spinner"></span>正在解析抖音作品（视频档位 / 图集图片）...</div>
            <template v-else-if="c.state === 'error'">
              <div class="alert alert-danger" style="font-size: 12.5px; word-break: break-word">{{ friendlyError(c.error) }}</div>
              <div class="dim">抖音解析基于公开分享页，无需登录；若触发平台风控校验或作品已删除/私密，会明确报错而不会伪造成功。</div>
              <div class="row"><button class="btn btn-sm" @click="resolveCard(c)">重试解析</button></div>
            </template>
            <template v-else-if="c.state === 'parsed' && c.data">
              <div class="bili-body">
                <img v-if="c.data.cover" :src="c.data.cover" class="bili-cover" alt="封面" referrerpolicy="no-referrer" @error="c.coverFailed = true" v-show="!c.coverFailed" />
                <div v-else class="bili-cover-ph">无封面</div>
                <div v-if="c.coverFailed" class="bili-cover-ph">封面加载失败</div>
                <div class="bili-meta">
                  <div class="bili-title" :title="c.data.title">{{ c.data.title || '未命名作品' }}</div>
                  <div class="dim">作者：{{ c.data.uploader || '-' }}<template v-if="c.data.author_uid">（{{ c.data.author_uid }}）</template> · 时长：{{ c.data.duration_str || fmtDuration(c.data.duration) }}</div>
                  <div class="dim">
                    <span class="badge" :class="c.data.is_note ? 'badge-success' : 'badge-info'" style="font-size: 11px">{{ c.data.is_note ? `图文笔记 · ${c.data.image_count} 张无水印原图` : '视频 · 无水印 MP4' }}</span>
                    <span v-if="c.width && c.height" class="badge badge-muted" style="font-size: 11px">{{ c.width }}×{{ c.height }}</span>
                    <span v-if="c.data.music_title" class="badge badge-muted" style="font-size: 11px" :title="c.data.music_title">音乐：{{ c.data.music_title.slice(0, 16) }}</span>
                  </div>
                </div>
              </div>

              <!-- 图集：缩略图预览 -->
              <template v-if="c.data.is_note">
                <div class="opt-group">
                  <span class="opt-label">图片预览（{{ c.data.image_count }} 张，均为无水印原图 .jpg）</span>
                  <div class="dy-images">
                    <a v-for="(u, i) in (c.data.images || []).slice(0, 12)" :key="i" :href="u" target="_blank" rel="noopener noreferrer" class="dy-img-a" :title="`在新窗口查看第 ${i + 1} 张原图`">
                      <img :src="u" class="dy-img" alt="图片" referrerpolicy="no-referrer" loading="lazy" />
                    </a>
                  </div>
                  <div v-if="(c.data.images || []).length > 12" class="dim">仅预览前 12 张，任务将下载全部 {{ c.data.image_count }} 张。</div>
                </div>
                <div class="alert alert-info" style="font-size: 12px">
                  下载内容：{{ c.data.image_count }} 张无水印原图（jpg，来自 images 列表），保存为 <code>标题_01.jpg ...</code>，不包含带抖音号水印的版本。
                </div>
              </template>

              <!-- 视频：清晰度档位 -->
              <template v-else>
                <div class="opt-group">
                  <span class="opt-label">清晰度（无水印，{{ c.data.qualities?.length || 0 }} 个档位）</span>
                  <div class="q-chips">
                    <button
                      v-for="q in c.data.qualities || []"
                      :key="q.id"
                      class="q-chip"
                      :class="{ selected: c.selected.qualityId === q.id }"
                      :title="q.size ? `约 ${fmtBytes(q.size)}（${q.ratio || '默认'} 档）` : '默认清晰度（未探测到具体大小）'"
                      @click="c.selected.qualityId = q.id"
                    >
                      {{ q.label }}
                      <span v-if="q.size" class="dim" style="font-size: 11px; margin-left: 4px">{{ fmtBytes(q.size) }}</span>
                      <span v-if="q.best" class="badge badge-success" style="font-size: 10px; padding: 0 4px; margin-left: 4px">最佳</span>
                    </button>
                    <span v-if="!(c.data.qualities || []).length" class="dim">该作品未返回可下载视频流</span>
                  </div>
                </div>
                <div class="alert alert-info" style="font-size: 12px">
                  下载内容：所选档位的无水印 MP4（<code>play</code> 接口，非带抖音 logo 的 <code>playwm</code>）；档位大小由 CDN 实测，文件名 <code>标题_档位.mp4</code>。不同清晰度以 CDN 实际返回为准。
                </div>
              </template>
            </template>
          </template>

          <!-- 视频号 -->
          <template v-else-if="c.type === 'sph'">
            <div v-if="c.state === 'resolving'" class="loading-block" style="padding: 18px"><span class="spinner"></span>正在解析视频号分享链接...</div>
            <template v-else-if="c.state === 'error'">
              <div class="alert alert-danger" style="font-size: 12.5px; word-break: break-word">{{ friendlyError(c.error) }}</div>
              <div class="dim">视频号仅支持「分享→复制链接」得到的公开分享链接（https://weixin.qq.com/sph/...），需在「设置」中配置腾讯元宝 Cookie；接口变化或链接失效时会明确报错，不会伪造成功。</div>
              <div class="row"><button class="btn btn-sm" @click="resolveCard(c)">重试解析</button></div>
            </template>
            <template v-else-if="c.state === 'parsed' && c.data">
              <div class="bili-body">
                <img v-if="c.data.cover" :src="c.data.cover" class="bili-cover" alt="封面" referrerpolicy="no-referrer" @error="c.coverFailed = true" v-show="!c.coverFailed" />
                <div v-else class="bili-cover-ph">无封面</div>
                <div v-if="c.coverFailed" class="bili-cover-ph">封面加载失败</div>
                <div class="bili-meta">
                  <div class="bili-title" :title="c.data.title">{{ c.data.title || '未命名视频' }}</div>
                  <div v-if="c.data.description" class="dim sph-desc" :title="c.data.description">{{ c.data.description }}</div>
                  <div class="dim">作者：{{ c.data.uploader || '-' }}<template v-if="c.data.author_uid">（{{ c.data.author_uid }}）</template> · 时长：{{ c.data.duration_str || fmtDuration(c.data.duration) }}</div>
                  <div class="dim">
                    <span class="badge badge-info" style="font-size: 11px">{{ (c.data.qualities || []).length ? '视频号 · 公开分享视频' : '视频号 · 仅公开基础信息' }}</span>
                    <span v-if="c.data.width && c.data.height" class="badge badge-muted" style="font-size: 11px">{{ c.data.width }}×{{ c.data.height }}</span>
                    <span v-if="c.data.has_cookie" class="badge badge-success" style="font-size: 11px">{{ c.data.cookie_source === 'shared' ? '已使用平台共享元宝 Cookie' : '已配置元宝 Cookie' }}</span>
                    <span v-else class="badge badge-warning" style="font-size: 11px">未配置元宝 Cookie</span>
                  </div>
                </div>
              </div>
              <div v-if="!(c.data.qualities || []).length" class="alert alert-warn" style="font-size: 12.5px">
                {{ c.data.auth_hint || '未取得可下载的视频流：请确认已在设置中保存有效的腾讯元宝 Cookie，并确认该作品为公开视频（非图集/直播/私密）。' }}
              </div>
              <div v-else class="opt-group">
                <span class="opt-label">清晰度（{{ c.data.qualities?.length || 0 }} 个可用）</span>
                <div class="q-chips">
                  <button
                    v-for="q in c.data.qualities || []"
                    :key="q.id"
                    class="q-chip"
                    :class="{ selected: c.selected.qualityId === q.id }"
                    :title="q.size ? `约 ${fmtBytes(q.size)}` : '下载开始时会重新解析获取最新直链'"
                    @click="c.selected.qualityId = q.id"
                  >
                    {{ q.label }}
                    <span v-if="q.size" class="dim" style="font-size: 11px; margin-left: 4px">{{ fmtBytes(q.size) }}</span>
                    <span v-if="q.best" class="badge badge-success" style="font-size: 10px; padding: 0 4px; margin-left: 4px">默认优先</span>
                  </button>
                </div>
              </div>
              <div v-if="(c.data.qualities || []).length" class="alert alert-info" style="font-size: 12px">
                视频直链有时效：任务开始下载时会重新解析获取最新直链，不会使用预览时的直链；所选内容以 MP4 流式保存，文件名 <code>标题[_h264|_h265].mp4</code>。下载使用 Chrome UA + 视频号 Referer，不需要元宝 Cookie 以外的凭证。
              </div>
            </template>
          </template>

          <!-- 夸克 -->
          <template v-else-if="c.type === 'quark'">
            <div v-if="c.state === 'resolving'" class="loading-block" style="padding: 18px"><span class="spinner"></span>正在解析分享链接...</div>
            <template v-else-if="c.state === 'error'">
              <div class="alert alert-danger" style="font-size: 12.5px; word-break: break-word">{{ friendlyError(c.error) }}</div>
              <div class="dim">夸克网盘解析依赖官方接口与有效 Cookie，接口变化或需验证码时会明确失败，不会伪造成功。</div>
              <div class="row"><button class="btn btn-sm" @click="resolveCard(c)">重试解析</button></div>
            </template>
            <template v-else-if="c.state === 'parsed' && c.data">
              <div class="row-between" style="font-size: 12.5px">
                <span class="muted">
                  共 {{ c.data.file_count }} 个文件<template v-if="c.data.folder_count">（来自 {{ c.data.folder_count }} 个文件夹）</template> · 总大小 {{ fmtBytes(c.data.total_size) }}
                </span>
                <span class="dim">
                  <template v-if="c.data.has_cookie">
                    {{ c.data.cookie_logged_in === false ? 'Cookie 已失效（未登录态）' : c.data.cookie_logged_in ? 'Cookie 已登录' : '带 Cookie' }}<template v-if="c.data.cookie_source === 'shared'">（平台共享）</template>
                  </template>
                  <template v-else>未配置 Cookie</template>
                </span>
              </div>
              <div v-if="c.data.has_cookie && c.data.cookie_logged_in === false" class="alert alert-warn" style="font-size: 12px">
                已保存的夸克 Cookie 当前不是有效登录态（可能已过期）。可匿名解析的分享不受影响；如需登录后才能查看的内容，请到「设置」重新获取 Cookie。
              </div>
              <div class="file-list" style="max-height: 200px; overflow-y: auto">
                <div v-for="(f, i) in c.data.files || []" :key="f.fid || i" class="file-row">
                  <input type="checkbox" :checked="c.selected.files.has(f.fid)" @change="toggleFile(c, f)" />
                  <span class="f-name" :title="f.path || f.name">📄 {{ f.path || f.name }}</span>
                  <span class="f-size">{{ fmtBytes(f.size) }}</span>
                </div>
                <div v-if="!(c.data.files || []).length" class="empty" style="padding: 14px">分享内没有可解析文件</div>
              </div>
              <div v-if="c.data.truncated" class="alert alert-warn" style="font-size: 12px">
                该分享文件数量超过 1000 个，仅列出前 1000 个文件，其余未展示。
              </div>
              <div class="alert alert-info" style="font-size: 12px">
                说明：下载需已配置有效登录态夸克 Cookie。创建任务后会先把所选文件转存到你的夸克网盘临时目录（名称 <code>LinkHub临时转存-xxxx</code>）获取下载直链，下载完成（或失败/取消）后自动删除临时文件；转存期间会临时占用相应网盘空间，空间不足时任务会明确失败并提示。Cookie 失效或接口变化时会如实报错，不会伪造成功。
              </div>
            </template>
          </template>

          <!-- BT -->
          <template v-else-if="c.type === 'bt'">
            <div v-if="c.state === 'resolving' || c.state === 'metadata'" class="row" style="gap: 10px; align-items: center">
              <span class="spinner"></span>
              <div class="grow">
                <div style="font-size: 13px">正在获取磁力元数据（可取消）...</div>
                <div class="dim">{{ c.metaMsg || '正在通过 aria2 获取 .torrent 元数据与文件列表，超时将转为后台继续获取' }}</div>
              </div>
              <button class="btn btn-sm btn-danger-ghost" @click="cancelMeta(c)">取消</button>
            </div>
            <template v-else-if="c.state === 'error'">
              <div class="alert alert-danger" style="font-size: 12.5px; word-break: break-word">{{ friendlyError(c.error) }}</div>
              <div class="row"><button class="btn btn-sm" @click="resolveCard(c)">重试获取元数据</button></div>
            </template>
            <template v-else-if="c.state === 'parsed' && c.data">
              <div class="row-between" style="font-size: 12.5px">
                <span class="muted">
                  任务名：{{ c.data.name || '-' }} · 总大小 {{ fmtBytes(c.data.total_size) }}
                  <span v-if="c.data.btih" class="mono dim"> · {{ c.data.btih.slice(0, 12) }}...</span>
                </span>
                <span class="dim">已选 {{ c.selected.indices.length }} / {{ (c.data.files || []).length }} 个文件</span>
              </div>
              <div class="file-list" style="max-height: 200px; overflow-y: auto">
                <div v-for="(f, i) in (c.data.files || []).slice(0, 200)" :key="i" class="file-row">
                  <input type="checkbox" :checked="c.selected.indices.includes(f.index)" @change="toggleBtFile(c, f)" />
                  <span class="f-name" :title="f.name">{{ f.name }}</span>
                  <span class="f-size">{{ fmtBytes(f.size) }}</span>
                </div>
                <div v-if="!(c.data.files || []).length" class="empty" style="padding: 14px">未获取到文件列表</div>
              </div>
              <div v-if="(c.data.files || []).length > 200" class="dim">仅展示前 200 个文件，任务将按已勾选项下载。</div>
              <div v-if="c.selected.indices.length === 0" class="alert alert-warn" style="font-size: 12px">
                未勾选任何文件时，将下载该种子全部文件。
              </div>
            </template>
            <template v-else-if="c.state === 'pending'">
              <div class="dim">等待解析...</div>
            </template>
          </template>

          <!-- 文件（torrent 上传结果复用 BT 结构） -->
          <div class="pcard-foot">
            <span class="dim">{{ footHint(c) }}</span>
            <div class="row">
              <button
                v-if="c.type === 'bilibili' || c.type === 'douyin' || c.type === 'sph' || c.type === 'quark' || c.type === 'bt'"
                class="btn btn-primary btn-sm"
                :disabled="creating || !canCreate(c)"
                @click="confirmOne(c)"
              >
                确认创建
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div v-else-if="extractedOnce && !extracting" class="card">
      <div class="empty">
        <div class="empty-icon">🔍</div>
        <div>未提取到支持的链接，请检查输入内容</div>
      </div>
    </div>

    <!-- 创建结果弹窗 -->
    <BaseModal v-model="resultVisible" title="创建任务结果" size="sm">
      <div v-if="createResult">
        <div v-if="createResult.created?.length" class="alert alert-success" style="margin-bottom: 10px">
          成功创建 {{ createResult.created.length }} 个任务：
          <span v-for="x in createResult.created" :key="x.id" class="badge badge-muted" style="margin: 2px">{{ x.task_no }}</span>
        </div>
        <div v-if="createResult.skipped?.length" class="alert alert-warn" style="flex-direction: column; gap: 4px">
          <div>跳过 {{ createResult.skipped.length }} 个：</div>
          <div v-for="(s, i) in createResult.skipped" :key="i" style="word-break: break-all">· {{ s.url?.slice(0, 80) }}：{{ s.reason }}</div>
        </div>
        <div v-if="!createResult.created?.length && !createResult.skipped?.length" class="muted">无任务被创建</div>
      </div>
      <template #footer>
        <button class="btn" @click="resultVisible = false">关闭</button>
        <router-link class="btn btn-primary" to="/tasks" @click="resultVisible = false">前往任务中心</router-link>
      </template>
    </BaseModal>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import BaseModal from '../components/BaseModal.vue'
import { useToastStore } from '../stores/toast'
import { useAuthStore } from '../stores/auth'
import {
  getEnv,
  extractLinks,
  parseBilibili,
  parseDouyin,
  parseSph,
  parseQuark,
  parseBtMetadata,
  cancelBtMetadata,
  uploadTorrent,
  confirmParse,
  getParseHistory,
} from '../api'
import { fmtBytes, fmtDuration, fmtTime, copyText, friendlyError, SOURCE_LABEL } from '../utils/format'

const router = useRouter()
const toast = useToastStore()
const auth = useAuthStore()

const env = reactive({ ytdlp: false, aria2: false, ffmpeg: false })
const envReady = ref(true)
const rawText = ref('')
const extracting = ref(false)
const extractingAll = ref(false)
const extractingOnce = ref(false)
const extractSummary = ref('')
const cards = ref([])
const creating = ref(false)
const resolvingAll = ref(false)
const uploading = ref(false)
const uploadPct = ref(0)
const resultVisible = ref(false)
const createResult = ref(null)
const inputHint = ref('')
const readingClip = ref(false)
const recentLinks = ref([])
const historyList = ref([])
const historyLoading = ref(false)

let uidSeq = 0
const uid = () => `c${++uidSeq}`

// 登录用户切换时清空本地历史/卡片并重新加载，避免沿用上一用户的解析记录（防缓存/串号）
const authUserId = computed(() => auth.user?.id || null)
watch(authUserId, () => {
  historyList.value = []
  recentLinks.value = []
  cards.value = []
  historyLoading.value = false
  loadHistory()
})

// ---- 解析历史 / 最近链接 ----
async function loadHistory() {
  if (historyLoading.value) return
  historyLoading.value = true
  try {
    const d = await getParseHistory()
    historyList.value = d?.history || []
    recentLinks.value = (d?.links || []).map((l) => ({ ...l, type: l.type || 'unknown' }))
  } catch {
    // 静默失败：历史仅作辅助，不打断主流程
  } finally {
    historyLoading.value = false
  }
}

function useRecentLink(l) {
  rawText.value = l.url
  inputHint.value = ''
  doExtract()
}

function reuseHistory(h) {
  const urls = (h.links || []).map((x) => x.url).filter(Boolean)
  if (!urls.length) return
  rawText.value = urls.join('\n')
  inputHint.value = ''
  doExtract()
}

// ---- 剪贴板识别 ----
async function readClipboard() {
  if (readingClip.value) return
  if (!navigator.clipboard || !navigator.clipboard.readText) {
    inputHint.value = '当前浏览器不允许读取剪贴板，请手动粘贴（Ctrl+V）到上方输入框。'
    toast.warn('浏览器不支持读取剪贴板，请手动粘贴（Ctrl+V）')
    return
  }
  readingClip.value = true
  try {
    const text = await navigator.clipboard.readText()
    if (!text || !text.trim()) {
      toast.warn('剪贴板为空或不是文本内容')
      return
    }
    rawText.value = text.slice(0, 20000)
    inputHint.value = ''
    // 简单判断是否包含受支持的链接特征
    if (!/(https?:\/\/|magnet:\?xt=urn:btih)/i.test(text)) {
      inputHint.value = '已从剪贴板填入文本，但未发现 http(s) 或磁力链接，请检查内容后点击「提取链接」。'
    } else {
      toast.ok('已从剪贴板读取文本，正在提取链接')
      await doExtract()
    }
  } catch {
    inputHint.value = '浏览器不允许读取剪贴板（未授权或非安全上下文），请手动粘贴（Ctrl+V）到上方输入框。'
    toast.warn('读取剪贴板被拒绝，请手动粘贴（Ctrl+V）')
  } finally {
    readingClip.value = false
  }
}

function onRawInput() {
  if (inputHint.value) inputHint.value = ''
}

const typeLabel = (t) => ({ bilibili: 'B站', douyin: '抖音', sph: '视频号', quark: '夸克', bt: 'BT 磁力', unknown: '不支持' }[t] || t)
const typeBadge = (c) => ({ bilibili: 'badge-info', douyin: 'badge-info', sph: 'badge-info', quark: 'badge-success', bt: 'badge-warning', unknown: 'badge-muted' }[c.type] || 'badge-muted')
const stateLabel = (c) => {
  if (c.type === 'unknown') return '已忽略'
  if (c.state === 'pending') return '待解析'
  if (c.state === 'resolving' || c.state === 'metadata') return c.type === 'bt' ? '获取元数据中' : '解析中'
  if (c.state === 'parsed') return '解析成功'
  if (c.state === 'error') return '解析失败'
  return c.state
}
const stateBadge = (c) => {
  if (c.type === 'unknown') return 'badge-muted'
  if (c.state === 'parsed') return 'badge-success'
  if (c.state === 'error') return 'badge-danger'
  if (c.state === 'resolving' || c.state === 'metadata') return 'badge-info'
  return 'badge-muted'
}

function footHint(c) {
  if (c.type === 'unknown') return '不进入队列'
  if (c.state === 'pending') return '等待解析'
  if (c.state === 'resolving' || c.state === 'metadata') return '解析中...'
  if (c.state === 'error') return '解析失败，无法创建任务'
  if (c.type === 'bilibili') return c.selected.audioOnly ? (env.ffmpeg ? '输出：仅音频 MP3' : '输出：仅音频（原始音频流）') : `清晰度：${(c.data?.qualities || []).find((q) => q.id === c.selected.qualityId)?.label || '自动最佳'}`
  if (c.type === 'douyin') {
    if (c.data?.is_note) return `输出：${c.data.image_count} 张无水印原图（jpg）`
    return `输出：${(c.data?.qualities || []).find((q) => q.id === c.selected.qualityId)?.label || '自动最佳'} 无水印 MP4`
  }
  if (c.type === 'sph') {
    if (!(c.data?.qualities || []).length) return '仅公开基础信息，需更新元宝 Cookie 后才能下载'
    return `输出：${(c.data?.qualities || []).find((q) => q.id === c.selected.qualityId)?.label || '默认优先档位'} MP4（开始时重新解析）`
  }
  if (c.type === 'quark') return `已选 ${c.selected.files.size} / ${c.data?.file_count || 0} 个文件`
  if (c.type === 'bt') return `已选 ${c.selected.indices.length} 个文件${c.selected.indices.length === 0 ? '（默认全部）' : ''}`
  return ''
}

function canCreate(c) {
  if (c.type === 'unknown') return false
  if (c.state !== 'parsed') return false
  if (c.type === 'bilibili') {
    if (c.selected.audioOnly) return true
    return !!(c.data && (c.data.qualities || []).length > 0 && c.selected.qualityId)
  }
  if (c.type === 'douyin') {
    if (c.data?.is_note) return (c.data.images || []).length > 0
    return !!(c.data && (c.data.qualities || []).length > 0 && c.selected.qualityId)
  }
  if (c.type === 'sph') {
    return !!(c.data && (c.data.qualities || []).length > 0 && c.selected.qualityId)
  }
  if (c.type === 'quark') {
    return c.selected.files.size > 0
  }
  if (c.type === 'bt') return true
  return false
}

const selectedReady = computed(() => cards.value.filter((c) => c.state === 'parsed' && canCreate(c)))

function newCard(type, url, extra = {}) {
  return {
    uid: uid(),
    url,
    type,
    reason: '',
    state: type === 'unknown' ? 'unknown' : 'pending',
    data: null,
    error: '',
    metaMsg: '',
    metaGid: '',
    coverFailed: false,
    selected: {
      qualityId: '',
      audioOnly: false,
      subtitleLang: '',
      files: new Set(),
      indices: [],
    },
    ...extra,
  }
}

function resetAll() {
  rawText.value = ''
  cards.value = []
  extractSummary.value = ''
  extractingOnce.value = false
}

async function doExtract() {
  extractSummary.value = ''
  inputHint.value = ''
  if (!rawText.value.trim()) {
    inputHint.value = '输入内容为空：请先粘贴包含链接的文本，或点击「从剪贴板识别」。'
    toast.warn('请先粘贴包含链接的文本')
    return
  }
  if (rawText.value.length > 20000) {
    inputHint.value = '输入内容超过 20000 字符上限，请分批提取。'
    toast.warn('输入内容过长，请分批提取')
    return
  }
  extracting.value = true
  extractingOnce.value = true
  try {
    const r = await extractLinks(rawText.value)
    const links = r.links || []
    if (!links.length) {
      cards.value = []
      extractSummary.value = r.msg || '未从文本中提取到任何链接'
      return
    }
    cards.value = links.map((l) => newCard(l.type, l.url, { reason: l.reason || '' }))
    extractSummary.value = `共提取 ${r.count} 条链接：有效 ${r.valid} 条，未知 ${r.unknown} 条`
    // 自动解析有效链接
    cards.value.filter((c) => c.type !== 'unknown').forEach((c) => resolveCard(c))
    loadHistory()
  } catch (e) {
    const msg = friendlyError(e.message || '提取失败')
    inputHint.value = msg
    toast.err(msg)
  } finally {
    extracting.value = false
  }
}

async function resolveAll() {
  const list = cards.value.filter((c) => c.type !== 'unknown')
  if (!list.length) return
  resolvingAll.value = true
  try {
    await Promise.all(list.map((c) => resolveCard(c)))
  } finally {
    resolvingAll.value = false
  }
}

async function resolveCard(c) {
  if (c.type === 'unknown') return
  c.state = 'resolving'
  c.error = ''
  try {
    if (c.type === 'bilibili') {
      const d = await parseBilibili(c.url)
      c.data = d
      const qs = d.qualities || []
      // 默认选择最高非会员清晰度
      const preferred = qs.find((q) => !q.need_vip) || qs[0]
      c.selected.qualityId = preferred ? preferred.id : ''
      c.selected.audioOnly = false
      c.selected.subtitleLang = ''
      c.state = 'parsed'
    } else if (c.type === 'douyin') {
      const d = await parseDouyin(c.url)
      c.data = d
      const qs = d.qualities || []
      // 默认选择最佳档位（best=true）；无则取第 1 个
      const preferred = qs.find((q) => q.best) || qs[0]
      c.selected.qualityId = preferred ? preferred.id : ''
      c.state = 'parsed'
    } else if (c.type === 'sph') {
      const d = await parseSph(c.url)
      c.data = d
      const qs = d.qualities || []
      // 默认优先 h264（best=true）；无则取第 1 个
      const preferred = qs.find((q) => q.best) || qs[0]
      c.selected.qualityId = preferred ? preferred.id : ''
      c.state = 'parsed'
    } else if (c.type === 'quark') {
      const d = await parseQuark(c.url)
      c.data = d
      c.selected.files = new Set((d.files || []).filter((f) => !f.is_dir).map((f) => f.fid))
      c.state = 'parsed'
    } else if (c.type === 'bt') {
      c.state = 'metadata'
      c.metaMsg = '正在通过 aria2 获取元数据（通常需要数秒至数十秒）'
      const d = await parseBtMetadata(c.url)
      if (d.status === 'metadata_pending') {
        // 超时仍未获取到：仍允许直接创建任务由下载器继续获取；这里给出可取消状态
        c.metaGid = d.gid
        c.data = { name: d.name || '', btih: d.btih || '', total_size: 0, files: [], pending: true }
        c.state = 'parsed'
        c.selected.indices = []
        c.metaMsg = d.msg || ''
      } else {
        c.data = d
        c.selected.indices = (d.files || []).map((f) => f.index)
        c.state = 'parsed'
      }
    }
  } catch (e) {
    c.state = 'error'
    c.error = e.message || '解析失败'
    loadHistory()
  }
}

async function cancelMeta(c) {
  if (c.metaGid) {
    try {
      await cancelBtMetadata(c.metaGid)
    } catch {
      /* ignore */
    }
  }
  // 移除卡片
  cards.value = cards.value.filter((x) => x.uid !== c.uid)
  toast.info('已取消元数据获取')
}

function onAudioOnly(c) {
  if (c.selected.audioOnly) {
    c.selected.audioOnly = true
  }
}

function toggleFile(c, f) {
  const s = new Set(c.selected.files)
  if (s.has(f.fid)) s.delete(f.fid)
  else s.add(f.fid)
  c.selected.files = s
}

function toggleBtFile(c, f) {
  const idx = c.selected.indices.indexOf(f.index)
  if (idx >= 0) c.selected.indices.splice(idx, 1)
  else c.selected.indices.push(f.index)
}

function removeCard(c) {
  cards.value = cards.value.filter((x) => x.uid !== c.uid)
}

function buildPayload(c) {
  if (c.type === 'bilibili') {
    const opts = { audio_only: !!c.selected.audioOnly }
    if (!c.selected.audioOnly) opts.quality_id = c.selected.qualityId
    if (c.selected.subtitleLang) opts.subtitle_lang = c.selected.subtitleLang
    const q = (c.data?.qualities || []).find((x) => x.id === c.selected.qualityId)
    return {
      source_type: 'bilibili',
      source_url: c.url,
      title: c.data?.title || c.url,
      options: { ...opts, quality_label: c.selected.audioOnly ? '仅音频' : q?.label || '', duration: c.data?.duration || 0, cover: c.data?.cover || '' },
    }
  }
  if (c.type === 'douyin') {
    const q = (c.data?.qualities || []).find((x) => x.id === c.selected.qualityId)
    const isNote = !!c.data?.is_note
    const opts = {
      aweme_id: c.data?.aweme_id || '',
      is_note: isNote,
      image_count: c.data?.image_count || 0,
      duration: c.data?.duration || 0,
      cover: c.data?.cover || '',
    }
    if (!isNote) {
      opts.quality_id = c.selected.qualityId
      opts.quality_label = q?.label || ''
      opts.total_size = Number(q?.size || 0)
    }
    return {
      source_type: 'douyin',
      source_url: c.url,
      title: c.data?.title || c.url,
      options: opts,
    }
  }
  if (c.type === 'sph') {
    const q = (c.data?.qualities || []).find((x) => x.id === c.selected.qualityId)
    return {
      source_type: 'sph',
      source_url: c.data?.share_url || c.url,
      title: c.data?.title || c.url,
      options: {
        share_url: c.data?.share_url || c.url,
        quality_id: c.selected.qualityId || 'h264',
        quality_label: q?.label || '',
        total_size: Number(q?.size || 0),
        duration: c.data?.duration || 0,
        cover: c.data?.cover || '',
        uploader: c.data?.uploader || '',
      },
    }
  }
  if (c.type === 'quark') {
    const files = (c.data?.files || []).filter((f) => c.selected.files.has(f.fid))
    return {
      source_type: 'quark',
      source_url: c.url,
      title: files[0]?.path || files[0]?.name || c.data?.share_title || '夸克分享',
      options: {
        pwd_id: c.data?.pwd_id,
        share_title: c.data?.share_title || '',
        file_fids: [...c.selected.files],
        file_names: files.map((f) => f.path || f.name),
        file_count: files.length,
        total_size: files.reduce((s, f) => s + (f.size || 0), 0),
      },
    }
  }
  if (c.type === 'bt') {
    const all = c.data?.files || []
    const chosen = c.selected.indices.length ? all.filter((f) => c.selected.indices.includes(f.index)) : all
    const total = chosen.reduce((s, f) => s + (f.size || 0), 0) || c.data?.total_size || 0
    const opts = {
      btih: c.data?.btih || '',
      file_indices: c.selected.indices.length ? [...c.selected.indices] : [],
      total_size: total,
    }
    if (c.data?.torrent_path) opts.torrent_path = c.data.torrent_path
    return {
      source_type: 'bt',
      source_url: c.url,
      title: c.data?.name || (c.url.startsWith('magnet:') ? c.url.slice(0, 80) : '种子任务'),
      options: opts,
    }
  }
  return null
}

async function confirmOne(c) {
  if (!canCreate(c)) return
  const payload = buildPayload(c)
  await doConfirm([payload], [c])
}

async function confirmAll() {
  const list = selectedReady.value
  if (!list.length) return
  const payloads = list.map((c) => buildPayload(c)).filter(Boolean)
  await doConfirm(payloads, list)
}

async function doConfirm(payloads, list) {
  if (creating.value) return
  creating.value = true
  try {
    const res = await confirmParse(payloads)
    const r = res?.data ?? res
    createResult.value = r
    resultVisible.value = true
    const createdUrls = new Set((r.created || []).map((x) => x.url))
    // 创建成功的卡片移除，被跳过的保留并提示
    cards.value = cards.value.filter((c) => !(createdUrls.has(c.url) && list.some((x) => x.uid === c.uid)))
    if (r.created?.length) toast.ok(`成功创建 ${r.created.length} 个任务`)
    if (r.skipped?.length) toast.warn(`有 ${r.skipped.length} 个任务被跳过：${r.skipped[0]?.reason || ''}`)
    if (!r.created?.length && !r.skipped?.length) toast.info('没有任务被创建')
    loadHistory()
  } catch (e) {
    toast.err(friendlyError(e.message || '创建任务失败'))
  } finally {
    creating.value = false
  }
}

async function onTorrentPick(e) {
  const file = e.target.files?.[0]
  e.target.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.torrent')) {
    toast.err('仅支持 .torrent 文件')
    return
  }
  if (file.size > 20 * 1024 * 1024) {
    toast.err('种子文件不能超过 20MB')
    return
  }
  uploading.value = true
  uploadPct.value = 0
  try {
    const d = await uploadTorrent(file, (ev) => {
      if (ev.total) uploadPct.value = Math.round((ev.loaded / ev.total) * 100)
    })
    const card = newCard('bt', `torrent://${d.name || file.name}`, { state: 'parsed' })
    card.data = { name: d.name || file.name, total_size: d.total_size || 0, files: d.files || [], torrent_path: d.torrent_path, btih: '' }
    card.selected.indices = (d.files || []).map((f) => f.index)
    card.url = `torrent://${d.name || file.name}`
    cards.value.unshift(card)
    extractSummary.value = `已上传种子：${d.name || file.name}，共 ${(d.files || []).length} 个文件，总大小 ${fmtBytes(d.total_size)}`
    toast.ok('种子解析成功')
  } catch (err) {
    toast.err(friendlyError(err.message || '种子解析失败'))
  } finally {
    uploading.value = false
  }
}

function loadEnv() {
  getEnv()
    .then((d) => {
      Object.assign(env, d)
      envReady.value = d.ytdlp || d.aria2
    })
    .catch(() => {
      envReady.value = false
    })
}

onMounted(() => {
  loadEnv()
  loadHistory()
})
</script>

<style scoped>
.pcard-failed {
  border-color: var(--c-danger);
}
.recent-links {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.link-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 4px 8px;
  border: 1px solid var(--c-border);
  border-radius: 8px;
  background: var(--c-bg-soft);
  color: var(--c-text);
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s;
}
.link-chip:hover {
  border-color: var(--c-primary);
}
.history-list {
  margin-top: 8px;
  max-height: 220px;
  overflow-y: auto;
  border: 1px solid var(--c-border);
  border-radius: 8px;
}
.history-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  font-size: 12px;
}
.history-row + .history-row {
  border-top: 1px dashed var(--c-border);
}
.dy-images {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
}
.dy-img-a {
  display: block;
  width: 76px;
  height: 76px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--c-border);
  background: var(--c-bg-soft);
}
.dy-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.sph-desc {
  font-size: 12.5px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
</style>
