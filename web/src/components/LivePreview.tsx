import { MonitorPlay, Play, Radio, Square, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import type { LiveChannel, LiveSource } from '../lib/types'
import { api } from '../lib/api'
import { Badge, Panel, Spinner, StatusDot } from './ui'

type Playback = {
  status: 'loading' | 'playing' | 'paused' | 'buffering' | 'error'
  resolution?: string
  message?: string
}

const playbackLabels = {
  loading: '连接中',
  playing: '播放中',
  paused: '已暂停',
  buffering: '缓冲中',
  error: '无法播放',
}

export function LivePreview({
  channel,
  source,
  autoStart,
}: {
  channel: LiveChannel | null
  source: LiveSource | undefined
  autoStart: boolean
}) {
  const [started, setStarted] = useState(autoStart)
  const [playback, setPlayback] = useState<Playback>({ status: 'loading' })
  const playing = started && playback.status === 'playing'
  const start = () => {
    setPlayback({ status: 'loading' })
    setStarted(true)
  }

  return (
    <Panel className="preview-panel">
      <div className="preview-heading">
        <div className="flex min-w-0 items-center gap-2">
          <MonitorPlay className="shrink-0 text-violet-300" size={17} aria-hidden="true" />
          <h2 className="truncate text-[15px] font-semibold" title={channel?.name}>
            直播预览{channel ? ` · ${channel.name}` : ''}
          </h2>
        </div>
        {source && (
          <Badge tone={playing ? 'mint' : 'neutral'} className="shrink-0">
            <StatusDot tone={playing ? 'mint' : 'muted'} />
            {started ? playbackLabels[playback.status] : '待播放'}
            {started && playback.resolution && <span className="tabular-nums">{playback.resolution}</span>}
          </Badge>
        )}
      </div>
      <div className="preview-screen">
        {source && started ? (
          <PreviewVideo source={source} playback={playback} onChange={setPlayback} onStop={() => setStarted(false)} />
        ) : (
          <div className="preview-idle">
            <div className="preview-idle-mark">
              {channel?.logo ? <img src={channel.logo.image_url} alt="" /> : <Radio size={29} aria-hidden="true" />}
            </div>
            {source ? (
              <button type="button" className="btn-signal" onClick={start}>
                <Play size={14} fill="currentColor" aria-hidden="true" />
                播放预览
              </button>
            ) : (
              <p>{channel ? '该频道暂无已启用的线路' : '选择频道后预览直播'}</p>
            )}
          </div>
        )}
      </div>
    </Panel>
  )
}

function PreviewVideo({
  source,
  playback,
  onChange,
  onStop,
}: {
  source: LiveSource
  playback: Playback
  onChange: Dispatch<SetStateAction<Playback>>
  onStop: () => void
}) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const sourceId = source.id

  useEffect(() => {
    const video = videoRef.current
    if (!video) return
    let disposed = false
    let failed = false
    let player: { destroy: () => void } | undefined
    const connection = new AbortController()
    const timeout = window.setTimeout(() => fail('连接直播线路超时，请稍后重试。'), 30_000)

    function fail(message: string) {
      if (disposed || failed) return
      failed = true
      window.clearTimeout(timeout)
      connection.abort()
      player?.destroy()
      player = undefined
      video?.pause()
      video?.removeAttribute('src')
      video?.load()
      onChange({ status: 'error', message })
    }

    function play() {
      video?.play().catch((error: DOMException) => {
        if (disposed || failed || error.name === 'AbortError') return
        if (error.name === 'NotAllowedError') {
          window.clearTimeout(timeout)
          onChange({ status: 'paused' })
        } else {
          fail('浏览器无法播放此线路，请切换线路或使用 IPTV 播放器。')
        }
      })
    }

    const onError = () => fail('无法加载视频，请检查线路可达性或媒体格式。')
    const onPlaying = () => {
      window.clearTimeout(timeout)
      onChange((previous) => ({ ...previous, status: 'playing' }))
    }
    video.addEventListener('error', onError)
    video.addEventListener('playing', onPlaying)

    async function connect() {
      try {
        const { format, url } = await api.livePreview(sourceId, connection.signal)
        if (disposed || failed || !video) return

        if (format === 'mpegts' || format === 'flv') {
          const { default: mpegts } = await import('mpegts.js')
          if (disposed || failed) return
          if (!mpegts.getFeatureList().mseLivePlayback) {
            fail('当前浏览器不支持这条直播流的预览。')
            return
          }
          const transport = mpegts.createPlayer(
            { type: format, isLive: true, url },
            { autoCleanupSourceBuffer: true },
          )
          player = transport
          transport.on(mpegts.Events.ERROR, (type) => {
            fail(type === mpegts.ErrorTypes.NETWORK_ERROR
              ? '收取直播数据失败，请切换线路或稍后重试。'
              : '浏览器无法解码此直播流。')
          })
          transport.attachMediaElement(video)
          transport.load()
          play()
          return
        }

        if (format === 'native' || (video.canPlayType('application/vnd.apple.mpegurl') && 'ManagedMediaSource' in window)) {
          video.src = url
          play()
          return
        }

        const { default: Hls } = await import('hls.js/light')
        if (disposed || failed || !video) return
        if (!Hls.isSupported()) {
          if (video.canPlayType('application/vnd.apple.mpegurl')) {
            video.src = url
            play()
          } else {
            fail('当前浏览器不支持 HLS 预览。')
          }
          return
        }
        const hls = new Hls({ backBufferLength: 15, maxBufferLength: 20 })
        player = hls
        hls.on(Hls.Events.MEDIA_ATTACHED, () => hls.loadSource(url))
        hls.on(Hls.Events.MANIFEST_PARSED, play)
        hls.on(Hls.Events.ERROR, (_, data) => {
          if (!data.fatal) return
          fail(data.type === Hls.ErrorTypes.NETWORK_ERROR
            ? '无法加载 HLS 播放列表或分片。'
            : '当前浏览器无法播放这条 HLS 线路。')
        })
        hls.attachMedia(video)
      } catch (error) {
        fail(error instanceof Error ? error.message : '无法启动预览，请稍后重试。')
      }
    }

    void connect()

    return () => {
      disposed = true
      window.clearTimeout(timeout)
      connection.abort()
      video.removeEventListener('error', onError)
      video.removeEventListener('playing', onPlaying)
      player?.destroy()
      video.pause()
      video.removeAttribute('src')
      video.load()
    }
  }, [onChange, sourceId])

  return (
    <>
      <video
        ref={videoRef}
        aria-label="直播视频"
        className="preview-video"
        controls
        muted
        playsInline
        onPause={() => onChange((previous) => previous.status === 'error' ? previous : { ...previous, status: 'paused' })}
        onWaiting={() => onChange((previous) => previous.status === 'playing' ? { ...previous, status: 'buffering' } : previous)}
        onResize={(event) => {
          const { videoWidth, videoHeight } = event.currentTarget
          if (videoWidth && videoHeight) {
            onChange((previous) => ({ ...previous, resolution: `${videoWidth} × ${videoHeight}` }))
          }
        }}
      />
      {(playback.status === 'loading' || playback.status === 'buffering') && (
        <div className="preview-notice pointer-events-none" role="status">
          <Spinner />
          {playback.status === 'loading' ? '正在连接直播线路' : '正在缓冲'}
        </div>
      )}
      {playback.status === 'error' && (
        <div className="preview-notice preview-error" role="alert">
          <TriangleAlert size={21} aria-hidden="true" />
          <span>{playback.message}</span>
          <button type="button" className="btn-ghost" onClick={onStop}>返回预览</button>
        </div>
      )}
      {playback.status !== 'error' && (
        <button type="button" className="preview-stop btn-ghost" onClick={onStop}>
          <Square size={12} aria-hidden="true" />
          停止预览
        </button>
      )}
    </>
  )
}
