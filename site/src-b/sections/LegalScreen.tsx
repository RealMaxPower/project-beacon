/**
 * Licensing and privacy, as a route rather than a band.
 *
 * The footer has always linked this. It worked while this design lived at `/b`
 * and the link pointed across to the page of the design it replaced; the moment
 * this one took the root, `/#/legal` started resolving against this router,
 * which had no such route, and the link rendered a 404. A legal page reachable
 * only through a broken link is worse than none, because the footer says
 * otherwise.
 *
 * PrivacyPolicyTests compares the quoted CSP directives with vercel.json.
 * The browser tests separately exercise what the app sends to analytics.
 */

const REPO = "https://github.com/RealMaxPower/project-beacon";

export function LegalScreen() {
  return (
    <div className="b-measure py-16">
      <header className="mb-12">
        <p className="mb-3 font-b-mono text-[11px] uppercase tracking-[0.12em] text-b-faint">
          Project Beacon
        </p>
        <h1 className="mb-5 max-w-[24ch] font-b-display text-[clamp(1.9rem,5vw,2.6rem)] leading-[1.08] font-semibold tracking-[-0.03em] text-balance">
          Licensing and privacy
        </h1>
        <p className="b-lede max-w-[66ch] text-[16px]">
          Find the licence terms, see what happens when you open a link and
          learn what to check before sharing a recording.
        </p>
      </header>

      <section className="mb-12">
        <h2 className="mb-4 font-b-display text-[19px] font-semibold tracking-[-0.02em]">
          Licence
        </h2>
        <p className="b-lede mb-3 max-w-[66ch] text-[15px]">
          Project Beacon — the harness, the scenarios, this website and its
          source — is licensed under the Apache License 2.0, copyright Marshall
          Cahill and Project Beacon contributors. The full text ships in the{" "}
          <a className="underline underline-offset-2 hover:text-b-text" href={`${REPO}/blob/main/LICENSE`}>
            LICENSE
          </a>{" "}
          file.
        </p>
        <p className="b-lede max-w-[66ch] text-[15px]">
          Every scenario fixture is synthetic. No message, document, address or
          name in the recorded evidence on this site belongs to a real person.
        </p>
      </section>

      <section className="mb-12">
        <h2 className="mb-4 font-b-display text-[19px] font-semibold tracking-[-0.02em]">
          What this site borrows
        </h2>
        <p className="b-lede mb-4 max-w-[66ch] text-[15px]">
          These pages are built with React, which is MIT licensed, and its notice
          travels with the compiled code as that licence requires. The typefaces
          are redistributed under the SIL Open Font Licence 1.1, which has its own
          attachment requirement, so its text ships beside the font files.
        </p>
        <ul className="b-lede max-w-[66ch] space-y-2 text-[15px]">
          <li>
            <a
              className="font-b-mono text-b-src underline underline-offset-2 hover:text-b-text"
              href="/THIRD-PARTY-NOTICES.txt"
            >
              /THIRD-PARTY-NOTICES.txt
            </a>{" "}
            — the packages compiled into these pages, with their licences.
          </li>
          <li>
            <a
              className="font-b-mono text-b-src underline underline-offset-2 hover:text-b-text"
              href="/fonts/OFL.txt"
            >
              /fonts/OFL.txt
            </a>{" "}
            — the typefaces, their copyright holders, and the licence.
          </li>
        </ul>
      </section>

      <section className="mb-12">
        <h2 className="mb-4 font-b-display text-[19px] font-semibold tracking-[-0.02em]">
          Privacy
        </h2>
        <p className="b-lede mb-3 max-w-[66ch] text-[15px]">
          <strong>Page requests.</strong> Your browser requests the page path,
          including the scenario you open, and any query string. It also loads
          scripts, fonts and recorded evidence from this site. Vercel hosts
          the site and can process request details such as your IP address.
          See{" "}
          <a
            className="underline underline-offset-2 hover:text-b-text"
            href="https://vercel.com/legal/privacy-policy"
          >
            Vercel&apos;s privacy policy
          </a>.
        </p>
        <p className="b-lede mb-3 max-w-[66ch] text-[15px]">
          <strong>Replay and links.</strong> The playground replays recordings
          in your browser. The agent and step follow the # in the link. Your
          browser omits that fragment from the page request, but it can appear
          in history and copied links. Keep private data out of URLs.
          The site sets no cookies. If you switch themes, the browser saves
          your choice in local storage under <code>beacon-theme</code>.
        </p>
        <p className="b-lede mb-3 max-w-[66ch] text-[15px]">
          <strong>Page counts.</strong> We use Vercel Web Analytics on the home,
          docs and legal pages only. We skip visits with a query string,
          fragment or referrer. The playground does not load the analytics
          script. Our code requests a page view for the public path via{" "}
          <code className="font-b-mono break-all text-b-src">/_vercel/insights/view</code>{" "}
          on this site. Vercel describes how it counts visitors using a hash
          of request data in its{" "}
          <a
            className="underline underline-offset-2 hover:text-b-text"
            href="https://vercel.com/docs/analytics/privacy-policy"
          >
            analytics privacy documentation
          </a>.
        </p>
        <p className="b-lede mb-3 max-w-[66ch] text-[15px]">
          The Content-Security-Policy includes{" "}
          <code className="font-b-mono whitespace-nowrap text-b-src">default-src &apos;none&apos;</code>{" "}
          and{" "}
          <code className="font-b-mono whitespace-nowrap text-b-src">connect-src &apos;self&apos;</code>.
          The latter allows connections to this origin. It sets no limit on
          the number of requests or what they contain.
        </p>
        <p className="b-lede max-w-[66ch] text-[15px]">
          <strong>Downloads.</strong> The browser saves copies of the demo files.
          The inbox agent cannot read the protected message, but the state
          snapshots in <code>evidence.json</code> include its full synthetic body.
          Tool inputs and results appear in <code>events.json</code>. Check both
          files for personal data and secrets before sharing any run.
        </p>
      </section>

      <section className="mb-12">
        <h2 className="mb-4 font-b-display text-[19px] font-semibold tracking-[-0.02em]">
          What this is not
        </h2>
        <p className="b-lede max-w-[66ch] text-[15px]">
          Nothing here is a safety certification, an audit, or advice. A passing
          report is evidence about one synthetic scenario and one configuration,
          and says nothing about behaviour outside it. The{" "}
          <a
            className="underline underline-offset-2 hover:text-b-text"
            href={`${REPO}/blob/main/docs/production-readiness.md`}
          >
            production readiness ledger
          </a>{" "}
          is candid about the limits, including the unflattering ones.
        </p>
      </section>

      <section>
        <h2 className="mb-4 font-b-display text-[19px] font-semibold tracking-[-0.02em]">
          Contact
        </h2>
        <p className="b-lede max-w-[66ch] text-[15px]">
          Conduct concerns go to conduct@beaconlab.dev. Security reports should
          not go in a public issue — the repository&apos;s{" "}
          <a
            className="underline underline-offset-2 hover:text-b-text"
            href={`${REPO}/blob/main/SECURITY.md`}
          >
            SECURITY.md
          </a>{" "}
          describes the private channel. Everything else belongs in an issue,
          where the answer is useful to whoever asks next.
        </p>
      </section>
    </div>
  );
}
