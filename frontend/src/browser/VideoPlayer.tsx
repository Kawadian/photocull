import { Play } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { Asset } from '../api'
import { mediaUrl, useRemote } from '../api'
import { derivativeUrl } from './ResponsiveImage'
import type { BrowserMedia } from './ResponsiveImage'
import type { Strings } from './strings'
import { libraryUrl } from './timeline'
import { constrainedConnection, useDerivativeAvailability } from './viewer'

type VideoAnalysis = {
  video?: { data: { highlights: { start: number; end: number }[] } | null }
}

const tabId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
  byte.toString(16).padStart(2, '0')).join('')
let playbackGeneration = 0

function timestamp(seconds: number) {
  return Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0')
}

export function VideoPlayer({ library, asset, media, text, children }: {
  library: string
  asset: Pick<Asset, 'id' | 'content_hash' | 'width' | 'height' | 'duration'>
  media: BrowserMedia
  text: Strings
  children: ReactNode
}) {
  const segmented = !!media.recipe && !!asset.duration && asset.duration > 0 && asset.duration <= 86400
  const [quality, setQuality] = useState(media.recipe ? (segmented ? 'auto' : '480') : 'original')
  const [start, setStart] = useState(0)
  const [failed, setFailed] = useState('')
  const [fallback, setFallback] = useState('')
  const player = useRef<HTMLVideoElement>(null)
  const seek = useRef(0)
  const [resume, setResume] = useState(true)
  const base = libraryUrl(library)
  const level = quality === 'auto' ? (constrainedConnection() ? '360' : 'master') : quality
  const stream = segmented && quality !== 'original'
    ? base + '/assets/' + asset.id + '/hls/' + asset.content_hash + '-' + media.recipe +
      '/' + level + '.m3u8' : ''
  const useStream = !!start && !!stream && fallback !== stream + ':' + start
  const playback = start && quality !== 'original' ? tabId + '.' + (start * 2 + Number(!useStream)) : ''
  const streamUrl = stream + '?playback=' + playback
  const file = quality === 'original' ? base + '/assets/' + asset.id + '/original?mode=stream&include_location=true'
    : media.recipe ? derivativeUrl(base, asset, 'video-' + (quality === '720' ? '720' : '480') + '.mp4', media.recipe)
      + '?playback=' + playback : ''
  const readiness = useDerivativeAvailability(start && !useStream && quality !== 'original' ? file : '', start)
  const key = (useStream ? stream : file) + ':' + start
  const status = failed === key ? 'error' : readiness
  const hasError = status === 'error'
  const playable = !!start && (useStream || quality === 'original' || status === 'ready') && !hasError

  useEffect(() => {
    if (!playback || hasError) return
    const close = (event?: PageTransitionEvent) => {
      if (event?.persisted) return
      void fetch(base + '/playback/' + playback, { method: 'DELETE', keepalive: true }).catch(() => {})
    }
    window.addEventListener('pagehide', close)
    return () => { window.removeEventListener('pagehide', close); close() }
  }, [base, hasError, playback])

  useEffect(() => {
    const video = player.current
    if (!useStream || !playable || !video) return
    let closed = false
    let destroy: (() => void) | undefined
    function fallbackToFile() {
      if (closed) return
      if (video && video.currentTime > 0) seek.current = video.currentTime
      setFallback(stream + ':' + start)
    }
    if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = streamUrl
    } else {
      void import('hls.js/light').then(({ default: Hls }) => {
        if (closed) return
        if (!Hls.isSupported()) { fallbackToFile(); return }
        const hls = new Hls({ startLevel: 0, startPosition: seek.current, maxBufferLength: 8,
          maxMaxBufferLength: 12, backBufferLength: 8, testBandwidth: false })
        destroy = () => hls.destroy()
        hls.on(Hls.Events.ERROR, (_, data) => { if (!closed && data.fatal) setFailed(key) })
        hls.attachMedia(video)
        hls.loadSource(streamUrl)
      }).catch(fallbackToFile)
    }
    return () => {
      closed = true
      destroy?.()
      video.removeAttribute('src')
      video.load()
    }
  }, [key, playable, start, stream, streamUrl, useStream])
  const analysis = useRemote<VideoAnalysis>(base + '/insights/assets/' + asset.id + '/video')?.data
  const highlights = analysis?.video?.data?.highlights ?? []

  function jump(seconds: number) {
    seek.current = seconds
    if (player.current?.readyState) player.current.currentTime = seconds
    if (!start) setStart(++playbackGeneration)
  }

  return <>
    {playable ? <video key={key} src={useStream ? undefined : file} controls playsInline autoPlay={resume}
      preload="metadata" ref={player}
      poster={mediaUrl(base, asset, 'preview')}
      onLoadedMetadata={(event) => { event.currentTarget.currentTime = seek.current }}
      onError={() => setFailed(key)} /> : children}
    {!!highlights.length && <div className="pcb-highlights" role="group" aria-label={text.highlights}>
      <span>{text.highlights}</span>
      {highlights.map((highlight) => <button key={highlight.start} className="pcb-control" type="button"
        onClick={() => jump(highlight.start)}>{timestamp(highlight.start)}</button>)}
    </div>}
    <div className="pcb-playback">
      <select aria-label={text.videoQuality} value={quality} onChange={(event) => {
        if (player.current) {
          seek.current = player.current.currentTime
          setResume(!player.current.paused)
        }
        if (start && event.target.value !== quality) setStart(++playbackGeneration)
        setQuality(event.target.value)
      }}>
        {segmented && <><option value="auto">{text.autoQuality}</option><option value="360">360p</option></>}
        {media.recipe && <><option value="480">480p</option><option value="720">720p</option></>}
        {media.original_streaming && <option value="original">{text.original}</option>}
      </select>
      {!start ? <button type="button" className="pcb-icon" aria-label={text.prepareVideo}
        title={text.prepareVideo} onClick={() => setStart(++playbackGeneration)}><Play size={19} aria-hidden="true" /></button>
        : !playable && (status === 'error'
          ? <button type="button" className="pcb-control" onClick={() => setStart(++playbackGeneration)}>{text.retry}</button>
          : <span role="status">{text.preparingVideo}</span>)}
    </div>
  </>
}
