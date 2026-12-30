import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { App, Dropdown } from 'antd';
import { errorText } from './api';
import {
  ArrowDownOutlined,
  ArrowRightOutlined,
  CloudOutlined,
  DownOutlined,
  PauseOutlined,
  PlayCircleOutlined,
  ScanOutlined,
  UpOutlined,
  DotChartOutlined,
} from '@ant-design/icons';
import type { DirectoryField } from './DirectorySettings';
import { dimensionLabels, numberLabel, type DirectoryFilters, type UserDashboard } from './UserCharts';
import type { ConstellationMode, mountConstellation } from './constellation';
import './constellation.css';

export const cloudDimensions = ['V', 'U', 'Y', 'BQ', 'BT', 'H'];
const views = [
  { key: 'portrait', name: '人像', icon: <ScanOutlined /> },
  { key: 'scatter', name: '散开', icon: <DotChartOutlined /> },
  { key: 'cloud', name: '词云', icon: <CloudOutlined /> },
] as const;
type Row = { id: string; fields: Record<string, string> };
type DirectoryData = {
  dashboard: UserDashboard;
  facets: Record<string, [string, number][]>;
  rows: Row[];
};
type DashboardActions = {
  filtered: boolean;
  filters: DirectoryFilters;
  filter: (code: string, value?: string | null) => void;
  open: (id: string) => void;
  resolveCard: (
    offset: number,
    signal: AbortSignal,
    group?: { code: string; name: string; count: number },
  ) => Promise<string | undefined>;
  showList: () => void;
};
type Props = {
  directory?: DirectoryData;
  loading: boolean;
  fields: DirectoryField[];
} & (DashboardActions | { onEnter: () => void });

// Restrict labels to options already sanitized and counted by the directory.
// IDs, contact data and unstructured text never serve as inferred user quotes.
function examples(data: DirectoryData, codes: string[], selected: DirectoryFilters) {
  const seen = new Set<string>();
  const rows = data.rows.slice(0, 30).map((row) => {
    for (const code of codes) {
      const values = row.fields[code]?.split(/[;；]/).map((s) => s.trim());
      const match = selected[code];
      const value = values?.find(
        (v) => (!match || v === match) && data.facets[code]?.some(([name]) => name === v),
      );
      if (value) return { id: row.id, code, value };
    }
    return { id: row.id, code: '', value: '用户档案' };
  });
  const distinct = rows.filter(({ value }) => {
    if (seen.has(value)) return false;
    seen.add(value);
    return true;
  });
  return [...distinct, ...rows.filter((row) => !distinct.includes(row))].slice(0, 5);
}

const tint = (i: number) => ({ '--tint': 'var(--t' + i + ')' }) as CSSProperties;

export function UserConstellation(props: Props) {
  const { directory, loading, fields } = props;
  const intro = 'onEnter' in props;
  const Member = intro ? 'span' : 'button';
  const filters: DirectoryFilters = intro ? {} : props.filters;
  const { message } = App.useApp();
  const lookup = useRef<AbortController | null>(null);
  const [locating, setLocating] = useState(false);
  const [folded, setFolded] = useState(false);
  const [mode, setMode] = useState<ConstellationMode>('portrait');
  const [choice, setChoice] = useState('');
  const [playing, setPlaying] = useState(() => !window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);
  const canvas = useRef<HTMLCanvasElement>(null);
  const engine = useRef<ReturnType<typeof mountConstellation> | null>(null);
  const total = directory?.dashboard.summary.all;
  // The anonymous portrait can start while the permission-scoped directory loads.
  const active = (intro || !!total) && !folded && !failed;
  const dimensions = directory?.dashboard.dimensions;
  const codes = cloudDimensions.filter(
    (k) => fields.some((t) => t.code === k && !t.is_private) && dimensions?.[k]?.values.length,
  );
  const code = codes.includes(choice) ? choice : codes.find((k) => dimensions![k].distinct > 1) || codes[0];
  const current = mode === 'cloud' && !code ? 'portrait' : mode;
  const selected = filters[code];
  // A multi-select profile can also match other tags. Zoom in on the clicked value only.
  const focused = current === 'cloud' && !!selected;
  const words: [string, number][] = focused ? [[selected!, total!]] : dimensions?.[code]?.values.slice(0, 5) || [];
  const cards =
    directory && !!total && (current !== 'cloud' || focused)
      ? examples(directory, [code, ...codes.filter((k) => k !== code)].filter(Boolean), filters)
      : [];

  function cancelLookup() {
    lookup.current?.abort();
    lookup.current = null;
    setLocating(false);
  }
  async function openCard(offset: number, cluster: number) {
    if (intro) return;
    lookup.current?.abort();
    const controller = new AbortController();
    lookup.current = controller;
    const word = current === 'cloud' && !focused ? words[cluster] : undefined;
    setLocating(true);
    try {
      const id = await props.resolveCard(
        offset,
        controller.signal,
        word ? { code, name: word[0], count: word[1] } : undefined,
      );
      if (id && !controller.signal.aborted) props.open(id);
    } catch (error) {
      if (!controller.signal.aborted) void message.warning(errorText(error));
    } finally {
      if (lookup.current === controller) {
        lookup.current = null;
        setLocating(false);
      }
    }
  }

  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)');
    const reduce = () => {
      if (media.matches) setPlaying(false);
    };
    media.addEventListener('change', reduce);
    return () => media.removeEventListener('change', reduce);
  }, []);

  useEffect(() => {
    if (!active || !canvas.current) return;
    const controller = new AbortController();
    const load = async () => {
      const [module, response] = await Promise.all([
        import('./constellation'),
        fetch(new URL('./portrait-points.bin', import.meta.url), { signal: controller.signal, cache: 'force-cache' }),
      ]);
      if (!response.ok) throw new Error('人像资源不可用');
      const mesh = await response.arrayBuffer();
      if (controller.signal.aborted || !canvas.current) return;
      engine.current = module.mountConstellation(canvas.current, mesh);
      setReady(true);
    };
    load().catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => {
      controller.abort();
      engine.current?.dispose();
      engine.current = null;
      setReady(false);
    };
  }, [active]);

  // React owns the accessible buttons and their content. Only their positions
  // and the canvas are animated, without a React update per animation frame.
  useLayoutEffect(() => {
    cancelLookup();
    if (active && ready && (intro || !loading))
      engine.current?.update({
        mode: current,
        total: loading ? 0 : total ?? 0,
        playing,
        focused,
        weights: words.map(([, n]) => n),
        openCard,
      });
    else engine.current?.suspend();
    return () => lookup.current?.abort();
  }, [active, ready, loading, directory, current, playing, focused, code, selected, intro]);

  const toggle = () => {
    if (failed) setFailed(false);
    else setFolded((v) => !v);
  };
  return (
    <section className="ud-sky" aria-label="用户沉淀">
      <div className="vl" data-compact={!intro && (folded || failed || total === 0)}>
        {!folded && !failed && (intro || total !== 0) && (
          <div className="vl-room" inert={intro} data-ready={ready && !loading} data-mode={current}>
            <canvas
              className="vl-field"
              ref={canvas}
              tabIndex={ready && !loading ? 0 : -1}
              aria-label="背景用户卡片，点击查看档案，拖动旋转。也可用方向键选择，按回车打开。"
            />
            <div className="vl-glow" />
            <span className="vl-card-hint" aria-hidden="true" hidden>
              查看档案 ↗
            </span>
            {locating && (
              <span className="vl-locating" role="status">
                正在打开用户档案…
              </span>
            )}
            {ready && !loading ? (
              <>
                {!intro && current === 'cloud' && (
                  <div className="vl-names">
                    {words.map(([name, n], i) => {
                      const pressed = selected === name;
                      const label = dimensionLabels[code] + ' · ' + name + ' · ' + numberLabel(n) + ' 人';
                      return (
                        <button
                          className="vl-word"
                          type="button"
                          key={name}
                          style={tint(i)}
                          title={label}
                          aria-label={(pressed ? '取消词云筛选 ' : '词云筛选 ') + label}
                          aria-pressed={pressed}
                          onClick={() => {
                            setChoice(code);
                            props.filter(code, pressed ? undefined : name);
                          }}
                        >
                          <span>{name}</span>
                          <small>{numberLabel(n)}</small>
                        </button>
                      );
                    })}
                  </div>
                )}
                <div className="vl-people">
                  {cards.map(({ id, code, value }, i) => {
                    const shortId = id.slice(0, 8).toUpperCase();
                    const label = code ? dimensionLabels[code] + ' · ' + value : value;
                    return (
                      <Member
                        className="vl-member"
                        key={id}
                        type={intro ? undefined : 'button'}
                        style={tint(i)}
                        title={intro ? undefined : label}
                        aria-label={intro ? undefined : '打开用户档案 ' + shortId + ' · ' + label}
                        onClick={intro ? undefined : () => {
                          cancelLookup();
                          props.open(id);
                        }}
                      >
                        <span className="vl-glass">
                          <canvas width={82} height={88} data-tone={i} aria-hidden="true" />
                          <span>
                            <small>{shortId}</small>
                            <b>{value}</b>
                          </span>
                        </span>
                      </Member>
                    );
                  })}
                </div>
              </>
            ) : !intro && (
              <div className="vl-loading" role="status">
                {loading ? '正在读取用户档案…' : '正在加载用户沉淀…'}
              </div>
            )}
          </div>
        )}
        <div className="vl-top">
          <div className="vl-title">
            <svg width="24" height="24" viewBox="0 0 26 26" fill="none" aria-hidden="true">
              <path
                d="M2 10v6M6.5 6v14M11 2v22M15.5 5.5v15M20 8v10M24 11v4"
                strokeWidth="2.3"
                strokeLinecap="round"
                stroke="currentColor"
              />
            </svg>
            <h3>用户沉淀</h3>
          </div>
          <div className="vl-total">
            {intro && total === undefined ? (loading ? '正在读取用户档案…' : '用户档案暂时不可用') : (
              <>
                <strong>{loading || total === undefined ? '—' : numberLabel(total)}</strong>
                {!intro && props.filtered ? '份匹配档案' : '份可见档案'}
              </>
            )}
            {!intro && current === 'cloud' && ready && code && !loading && (
              <Dropdown
                trigger={['click']}
                menu={{
                  selectedKeys: [code],
                  items: codes.map((k) => ({ key: k, label: dimensionLabels[k] })),
                  onClick: ({ key }) => setChoice(key),
                }}
              >
                <button type="button" className="vl-dimension" aria-label="切换词云维度">
                  {dimensionLabels[code]} <DownOutlined />
                </button>
              </Dropdown>
            )}
          </div>
        </div>
        {intro && failed && <div className="vl-loading" role="status">人像暂时无法显示，仍可进入工作台</div>}
        {intro ? (
          <button type="button" className="vl-enter" onClick={props.onEnter}>
            <span>进入工作台 <ArrowRightOutlined aria-hidden="true" /></span>
          </button>
        ) : (
          <div className="vl-links">
            <button type="button" onClick={props.showList} aria-label="查看明细">
              查看明细 <ArrowDownOutlined />
            </button>
            {failed ? (
              <button type="button" onClick={toggle}>
                重试动效
              </button>
            ) : (
              total !== 0 && (
                <button
                  type="button"
                  onClick={toggle}
                  aria-expanded={!folded}
                  aria-label={folded ? '展开用户沉淀' : '收起用户沉淀'}
                >
                  {folded ? <DownOutlined /> : <UpOutlined />}
                </button>
              )
            )}
          </div>
        )}
        {!intro && active && ready && !loading && (
          <div className="vl-foot">
            <div className="vl-tools" role="group" aria-label="卡片形态">
              {views.map(({ key, icon, name }) => (
                <button
                  type="button"
                  key={key}
                  aria-label={name}
                  aria-pressed={current === key}
                  disabled={key === 'cloud' && !code}
                  title={key === 'cloud' && !code ? '暂时没有可见标签' : undefined}
                  onClick={() => setMode(key)}
                >
                  {icon}
                  {name}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="vl-freeze"
              aria-label={playing ? '暂停动效' : '播放动效'}
              onClick={() => setPlaying((p) => !p)}
            >
              {playing ? <PauseOutlined /> : <PlayCircleOutlined />}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
