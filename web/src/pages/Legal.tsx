import type { ReactNode } from "react";
import { Link } from "react-router";

import { useAuthConfig } from "@/api/hooks";
import { Logo } from "@/components/Logo";

/*
 * Privacy and Terms: plain, public pages that describe what the code actually does. The retention
 * periods are the deployment defaults (sign-in links 15 minutes, access requests 30 days, audit
 * records 365 days, backups 7 days); change them here if an operator changes them.
 */

const UPDATED = "15 December 2026";

function LegalPage({ title, children }: { title: string; children: ReactNode }) {
  const { contactEmail } = useAuthConfig();
  return (
    <div className="min-h-dvh px-4 py-10 sm:px-6">
      <header className="mx-auto flex max-w-2xl items-center justify-between">
        <Link to="/" className="text-lg">
          <Logo />
        </Link>
        <nav aria-label="Policies" className="flex gap-4 text-sm text-muted">
          <Link to="/privacy" className="hover:text-ink">
            Privacy
          </Link>
          <Link to="/terms" className="hover:text-ink">
            Terms
          </Link>
        </nav>
      </header>
      <main className="mx-auto mt-10 max-w-2xl">
        <h1 className="text-3xl font-extrabold tracking-tight">{title}</h1>
        <p className="mt-2 text-sm text-subtle">Last updated {UPDATED}</p>
        <div className="mt-8 flex flex-col gap-6 text-[0.95rem] leading-relaxed text-muted [&_h2]:text-lg [&_h2]:font-bold [&_h2]:text-ink [&_li]:mt-1 [&_ul]:list-disc [&_ul]:pl-5">
          {children}
          <section>
            <h2>Contact</h2>
            <p className="mt-2">
              {contactEmail ? (
                <>
                  Questions, requests or a problem to report? Write to{" "}
                  <a
                    href={`mailto:${contactEmail}`}
                    className="font-semibold text-accent underline"
                  >
                    {contactEmail}
                  </a>
                  .
                </>
              ) : (
                "Use the contact details the operator of this site gave you."
              )}
            </p>
          </section>
        </div>
      </main>
    </div>
  );
}

/** What SightGuard stores, why, for how long, and how to remove it. */
export function Privacy() {
  return (
    <LegalPage title="Privacy">
      <p>
        SightGuard is a small, invite-only service run by one person. It keeps only what it needs to
        give you a private image library, and nothing is sold or shared for advertising.
      </p>
      <section>
        <h2>What is stored</h2>
        <ul className="mt-2">
          <li>Your email address, to sign you in and to tell you about your access.</li>
          <li>
            The images you upload, a cleaned copy (metadata such as location removed), the scan
            result, and the text and search data derived from them.
          </li>
          <li>API keys and sign-in sessions, stored only as one-way hashes.</li>
          <li>
            A security log of actions (such as sign-in, upload, delete) with time and IP address,
            used to detect and investigate abuse.
          </li>
          <li>If you ask for access without an invite, your email address and when you asked.</li>
        </ul>
      </section>
      <section>
        <h2>How long</h2>
        <ul className="mt-2">
          <li>Sign-in links: 15 minutes, single use.</li>
          <li>Access requests: deleted after 30 days unless you are invited.</li>
          <li>Security log: 365 days.</li>
          <li>Your account and images: until you delete them.</li>
          <li>Encrypted backups: 7 days, so deleted data leaves the backups within a week.</li>
        </ul>
      </section>
      <section>
        <h2>Where it goes</h2>
        <p className="mt-2">
          Images are processed on SightGuard's own server: they are not sent to outside AI services.
          Emails are delivered through Google's Gmail. There are no ads, trackers or third-party
          analytics, and the only cookie is the one that keeps you signed in.
        </p>
      </section>
      <section>
        <h2>Your control</h2>
        <p className="mt-2">
          You can delete any image at any time, and delete your whole account from the Account page:
          that erases your images, keys, sessions and sign-in data at once. The security log then
          holds only opaque IDs, never your email or images.
        </p>
      </section>
    </LegalPage>
  );
}

/** The rules for using this early-access service. */
export function Terms() {
  return (
    <LegalPage title="Terms">
      <p>
        SightGuard is an early-access, invite-only service offered free of charge and as is. By
        using it you agree to these terms.
      </p>
      <section>
        <h2>Your content</h2>
        <p className="mt-2">
          Images you upload stay yours. You allow SightGuard only to store, scan and process them to
          provide the service to you. Upload only images you have the right to use.
        </p>
      </section>
      <section>
        <h2>Acceptable use</h2>
        <ul className="mt-2">
          <li>No illegal content, and nothing that exploits or harms others.</li>
          <li>No personal data about other people that you have no right to share.</li>
          <li>
            No attempts to break, overload or get around the service's limits or security. Security
            research is welcome when reported privately first.
          </li>
          <li>One account per person; do not share sign-in links or API keys.</li>
        </ul>
      </section>
      <section>
        <h2>Limits and changes</h2>
        <p className="mt-2">
          Storage, uploads and requests are limited. Content that breaks these terms may be removed
          and accounts disabled, and the service may change or end; you will be told by email where
          possible so you can download your images first.
        </p>
      </section>
      <section>
        <h2>No warranty</h2>
        <p className="mt-2">
          The scanner lowers the risk of hidden instructions reaching AI tools but cannot catch
          everything. The service is provided without warranties, and to the extent the law allows,
          without liability for loss of data or for decisions made using it. Keep your own copies of
          important images.
        </p>
      </section>
    </LegalPage>
  );
}
