import Icon from '../Icon.jsx';
import './styles.css';
import '../../pc/home/styles.css';
import '../../mobile/home/styles.css';

export default function StartPage({ copy, onStart }) {
  return (
    <>
      <div className="page-atmosphere" aria-hidden="true">
        <pre className="page-atmosphere__trace page-atmosphere__trace--left">{`0x004F  8A 2F 00 C1
0x0050  01 FF 7E 09
        · · ·
10100110 00110101
01001101 11010010
0x0064  7B 00 A4 3D
        · · ·
01101001 10100011
0x008A  E1 09 4F 00`}</pre>
        <pre className="page-atmosphere__trace page-atmosphere__trace--right">{`01101000 00101111
0x00C1  4E 09 00 F2
        · · ·
0x00D4  A7 3C 01 8F
10110010 01101001
01011010 10100110
        · · ·
0x00E8  00 F1 7E 2A
01110110 00011010`}</pre>
      </div>
      <main className="home" aria-labelledby="page-title">
        <section className="container home__intro" aria-labelledby="page-title">
          <p className="home__eyebrow">{copy.eyebrow}</p>
          <h1 id="page-title">
            {copy.headline[0]}
            <br />
            <span>{copy.headline[1]}</span>
          </h1>
          <p className="home__description">
            {copy.description[0]}
            <br />{' '}
            {copy.description[1]}
          </p>
          <div className="home__action">
            <button
              className="action-button home__start"
              type="button"
              aria-describedby="simulation-notice"
              onClick={onStart}
            >
              <Icon name="monitor" size={21} strokeWidth={1.7} />
              {copy.start}
              <Icon className="home__arrow" name="arrow" size={20} strokeWidth={2} />
            </button>
            <p className="home__notice" id="simulation-notice">
              <Icon name="shield" size={15} strokeWidth={1.8} />
              {copy.notice}
            </p>
          </div>
        </section>

        <div className="home__backlight" aria-hidden="true" />

        <section className="container home__steps" aria-labelledby="steps-title">
          <h2 id="steps-title">{copy.stepsTitle}</h2>
          <ol className="home__step-list">
            {copy.steps.map((step, index) => (
              <li className="home__step" key={step.title}>
                <span className="home__step-number" aria-hidden="true">0{index + 1}</span>
                <div>
                  <h3>{step.title}</h3>
                  <p>{step.description}</p>
                </div>
              </li>
            ))}
          </ol>
        </section>
      </main>
    </>
  );
}
