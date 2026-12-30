// One illustration is mounted at a time, only while the live desktop is hidden.
function Materials() {
  return (
    <defs>
      <linearGradient id="edge" x2=".28" y2="1">
        <stop stopColor="#f5f5fa" />
        <stop offset=".3" stopColor="#92929e" />
        <stop offset=".68" stopColor="#4b4b54" />
        <stop offset="1" stopColor="#797984" />
      </linearGradient>
      <linearGradient id="body" x2=".15" y2="1">
        <stop stopColor="#6b6c76" />
        <stop offset=".1" stopColor="#44454e" />
        <stop offset=".8" stopColor="#24252b" />
        <stop offset="1" stopColor="#17171b" />
      </linearGradient>
      <linearGradient id="glass" x2=".7" y2="1">
        <stop stopColor="#42434c" />
        <stop offset=".52" stopColor="#17181e" />
        <stop offset="1" stopColor="#09090c" />
      </linearGradient>
      <linearGradient id="silver" x2=".45" y2="1">
        <stop stopColor="#fff" />
        <stop offset=".54" stopColor="#e1e1e8" />
        <stop offset="1" stopColor="#9d9eab" />
      </linearGradient>
      <linearGradient id="stand" x2="0" y2="1">
        <stop stopColor="#101015" />
        <stop offset=".75" stopColor="#676873" />
        <stop offset="1" stopColor="#aaaab6" />
      </linearGradient>
      <radialGradient id="footlight">
        <stop stopColor="#c9c9da" stopOpacity=".24" />
        <stop offset="1" stopColor="#c9c9da" stopOpacity="0" />
      </radialGradient>
      <pattern id="dots" width="6" height="6" patternUnits="userSpaceOnUse">
        <circle cx="3" cy="3" r=".7" fill="#fff" opacity=".16" />
      </pattern>
    </defs>
  );
}

function Badge({ children, x = 116, y = 85 }) {
  return (
    <g transform={`translate(${x} ${y})`} strokeWidth="3.3" fill="none" stroke="#25252b">
      <circle r="22" fill="#111116" stroke="#09090d" opacity=".65" />
      <circle r="20" fill="url(#silver)" stroke="#f6f6fa" strokeWidth="1" />
      {children}
    </g>
  );
}

function Server({ offline }) {
  return (
    <>
      {[23, 60].map(y => (
        <g key={y} transform={`translate(25 ${y})`}>
          <rect y="2" width="100" height="32" rx="9" fill="#08080a" />
          <rect width="100" height="31" rx="8" />
          <rect x="5" y="5" width="90" height="21" rx="5" fill="url(#glass)" stroke="#141418" />
          <circle className={offline ? '' : 'blink'} cx="17" cy="15.5" r="3" fill="white" />
          <path d="M63 12v7m6-7v7m6-7v7m6-7v7" stroke="#9696a0" strokeWidth="2" />
        </g>
      ))}
      {offline ? <Badge><path d="M-6-6 6 6M6-6-6 6" /></Badge> : (
        <g className="inspect">
          <path d="m119 84 16 16" stroke="#151519" strokeWidth="11" />
          <path d="m119 84 16 16" stroke="url(#silver)" strokeWidth="8" />
          <circle cx="105" cy="71" r="21" fill="url(#glass)" fillOpacity=".9" stroke="url(#silver)" strokeWidth="5" />
          <path d="M92 71a13 13 0 0 1 13-13" fill="none" stroke="white" strokeWidth="2.5" />
        </g>
      )}
    </>
  );
}

function Monitor({ phase }) {
  return (
    <>
      <path d="M63 82h34l4 22H59Z" fill="url(#stand)" stroke="#5f5f69" />
      <rect x="49" y="104" width="62" height="4" rx="2" fill="url(#edge)" />
      <rect x="22" y="15" width="116" height="76" rx="10" strokeWidth="1.4" />
      <rect x="27" y="20" width="106" height="66" rx="6" fill="url(#glass)" stroke="#08080b" strokeWidth="2" />
      <rect x="28" y="21" width="104" height="64" rx="5" fill="url(#dots)" stroke="none" />
      <path d="M28 67V26q0-5 5-5h78Z" fill="white" opacity=".045" stroke="none" />
      {phase === 'available' && (
        <>
          <path d="m63 52 12 12 23-25" fill="none" stroke="url(#silver)" strokeWidth="6" />
          <g transform="translate(109 67) rotate(-6)" fill="url(#silver)">
            <path d="M0 0 33 21 20 23 25 35 18 38 13 26 5 35Z" stroke="#16161b" strokeWidth="5" />
            <path d="M0 0 33 21 20 23 25 35 18 38 13 26 5 35Z" stroke="#fff" />
          </g>
        </>
      )}
      {phase === 'busy' && (
        <>
          <circle cx="80" cy="43" r="10" fill="url(#silver)" />
          <path d="M60 71c0-18 40-18 40 0z" fill="url(#silver)" stroke="none" />
          <Badge x={121} y={84}><path d="M0-10V0l7 4" /></Badge>
        </>
      )}
      {phase === 'connecting' && [0, 1, 2].map(i => (
        <circle key={i} cx={62 + i * 18} cy="53" r="4" fill="#fff" className="blink" style={{animationDelay: i * .18 + 's'}} />
      ))}
      {phase === 'reconnecting' && (
        <path fill="none" stroke="url(#silver)" strokeWidth="3.5" d="M63 50a17 17 0 0 1 30-7l3 5m0-11v11H85M97 56a17 17 0 0 1-30 7l-3-5m0 11V58h11" />
      )}
    </>
  );
}

function Layers({ restoring }) {
  return (
    <>
      {[2, 1, 0].map(i => (
        <g key={i} transform={`translate(0 ${i * 18})`}>
          <g className="layer" style={{animationDelay: i * .2 + 's'}}>
            <path d="M25 41v7q0 2 4 4l46 20q5 2 10 0l46-20q4-2 4-4v-7Z" fill="url(#glass)" stroke="#54555e" />
            <path d="M29 37 75 17q5-2 10 0l46 20q8 4 0 8L85 65q-5 2-10 0L29 45q-8-4 0-8Z" />
            <path d="M43 41 80 25l37 16-37 16Z" fill="url(#dots)" stroke="#fafafa" strokeOpacity=".18" />
          </g>
        </g>
      ))}
      {restoring && <Badge y={88}><path className="restore-arrow" d="M-10-10v9h9m-9 0a10 10 0 1 1 3 8" /></Badge>}
    </>
  );
}

function Record({ phase }) {
  let symbol = <path d="M0-10V2M0 10v.01" strokeWidth="4.2" />;
  if (phase === 'resultSaved') symbol = <path d="m-9 0 6 6L9-6" />;
  if (phase === 'resultInterrupted' || phase === 'resultConnectionTimeout') {
    symbol = <path d="M-4-7V7M4-7V7" strokeWidth="4.5" />;
  }

  return (
    <>
      <path d="M50 13h41l22 22v59q0 9-9 9H50q-9 0-9-9V22q0-9 9-9Z" />
      <path d="M91 13v15q0 7 7 7h15Z" fill="url(#edge)" />
      <path d="M56 35h17M56 51h42M56 63h35M56 75h19" stroke="url(#silver)" strokeWidth="3.5" />
      <Badge x={110} y={86}>
        {symbol}
      </Badge>
    </>
  );
}

function Illustration({ phase }) {
  switch (phase) {
    case 'serviceChecking':
      return <Server />;
    case 'replaced':
      return <Monitor phase="busy" />;
    case 'preparationFailed':
      return <Record phase="resultInterrupted" />;
    case 'waiting':
      return <Monitor phase="connecting" />;
    case 'consent':
    case 'connectionReady':
    case 'available':
    case 'busy':
    case 'connecting':
    case 'reconnecting':
      return <Monitor phase={phase === 'connectionReady' ? 'available' : phase} />;
    case 'starting':
    case 'preparing':
      return <Layers />;
    case 'ending':
    case 'expired':
    case 'resetting':
      return <Layers restoring />;
    case 'resultSaved':
    case 'resultInterrupted':
    case 'resultConnectionTimeout':
    case 'resultResetFailed':
    case 'resultUnavailable':
      return <Record phase={phase} />;
    default:
      return <Server offline />;
  }
}

export default function StateArt({ phase }) {
  return (
    <svg className="experience__art" viewBox="0 0 160 124" fill="url(#body)" stroke="url(#edge)"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <Materials />
      <ellipse cx="80" cy="110" rx="78" ry="10" fill="url(#footlight)" stroke="none" />
      <Illustration phase={phase} />
    </svg>
  );
}
