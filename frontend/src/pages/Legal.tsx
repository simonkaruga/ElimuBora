import { ReactNode } from "react";
import { Link } from "react-router-dom";

const COMPANY = "Avinaya Solutions Ltd";
const PHONE = "+254797033513";
const PHONE_SHOWN = "0797 033 513";
const UPDATED = "21 December 2026";

function Doc({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="legal">
      <header className="legal-top"><Link to="/" className="legal-brand">ElimuBora</Link><Link to="/login">Sign in</Link></header>
      <article className="legal-body">
        <h1>{title}</h1>
        <p className="muted">Last updated {UPDATED}</p>
        {children}
        <h2>Contact</h2>
        <p>{COMPANY}, Kenya. Phone or WhatsApp <a href={`tel:${PHONE}`}>{PHONE_SHOWN}</a>.</p>
        <p className="muted small"><Link to="/privacy">Privacy policy</Link> · <Link to="/terms">Terms of service</Link></p>
      </article>
    </div>
  );
}

export function Privacy() {
  return (
    <Doc title="Privacy policy">
      <p>ElimuBora is a school management system built and run by {COMPANY}. This policy explains what personal data
        the system holds, why, who it is shared with, and the rights you have under Kenya's Data Protection Act, 2019.</p>

      <h2>Who is responsible</h2>
      <p>Each school decides what it records about its learners, parents and staff, so the school is the <strong>data
        controller</strong> for that information. {COMPANY} keeps and processes it on the school's behalf and only on its
        instructions, as the <strong>data processor</strong>. For questions about a child's records, contact the school
        first. {COMPANY} is the controller only for the contact and billing details of the schools that use ElimuBora.</p>

      <h2>What is held</h2>
      <ul>
        <li><strong>Learners:</strong> name, admission and UPI numbers, grade and class, date of birth and gender where the
          school records them, photo, attendance, assessment marks and report cards, homework, fee invoices and payments,
          transport and boarding details, discipline records, and sick-bay visits.</li>
        <li><strong>Parents and guardians:</strong> name, phone number, relationship to the learner, payments made, and
          messages sent to or received from them.</li>
        <li><strong>Staff:</strong> name, phone, email, role, and where the school uses HR and payroll, salary, statutory
          numbers (KRA PIN, NSSF, SHA) and leave.</li>
        <li><strong>Everyone who signs in:</strong> sign-in times and an activity log of changes made.</li>
      </ul>
      <p>Health and discipline records are sensitive. They are shown only to the staff roles that need them, and parents
        are told when a child is sent home or to hospital, not why.</p>

      <h2>Why it is used</h2>
      <p>To run the school: admissions, teaching records, report cards, fee billing and collection, payroll, communication
        with parents, and the reports schools must give the Ministry of Education and KRA. ElimuBora does not sell personal
        data, does not show advertising, and does not use school data for any purpose of its own.</p>

      <h2>Children's data</h2>
      <p>The school collects learners' data with the consent of a parent or guardian, as the Act requires for children,
        and only what it needs for the child's education and welfare.</p>

      <h2>Who it is shared with</h2>
      <p>Only the services needed to do what the school asks:</p>
      <ul>
        <li><strong>Safaricom (M-Pesa)</strong> for fee payments, which go straight to the school's own paybill.</li>
        <li><strong>SMS and WhatsApp providers</strong> (Africa's Talking, Meta) to deliver messages to parents and sign-in codes.</li>
        <li><strong>KRA</strong> when the school signs fee invoices through eTIMS.</li>
        <li><strong>Anthropic</strong>, only if the school leaves the optional AI helper on: questions, report-card drafts
          and parent messages are sent to it to draft answers that staff check. A director can switch it off under Setup.</li>
        <li><strong>The hosting provider</strong> that runs ElimuBora's servers and keeps encrypted backups.</li>
      </ul>
      <p>Some of these providers process data outside Kenya. {COMPANY} only uses providers that protect it to the
        standard the Act requires.</p>

      <h2>How it is protected</h2>
      <p>Each school's records are kept apart from every other school's by the database itself, not only by the
        application. Connections are encrypted. Sign-in attempts are limited. School leaders and {COMPANY}'s own staff
        can use two-step sign-in, and {COMPANY}'s staff must. Backups are encrypted and tested by restoring them.
        {COMPANY}'s team can look at a school's screens only when helping it, read-only and for a limited time; the
        school sees every such visit and can switch this access off.</p>

      <h2>How long it is kept</h2>
      <p>For as long as the school uses ElimuBora, and as long as the law requires the school to keep financial records.
        The school can download all its data at any time. When a school leaves, {COMPANY} gives it a full copy and then
        deletes the school's data, apart from what the law requires us to keep, within 90 days. Backups expire on their
        own schedule.</p>

      <h2>Your rights</h2>
      <p>You may ask to see the data held about you or your child, to have mistakes corrected, to have data deleted when
        it is no longer needed, and to object to its use. Ask the school first; {COMPANY} will help the school answer. You
        can also complain to the Office of the Data Protection Commissioner (odpc.go.ke).</p>

      <h2 id="delete">Deleting your parent app account</h2>
      <p>To delete your ElimuBora parent account, ask the school office, or call or WhatsApp {COMPANY} on{" "}
        <a href={`tel:${PHONE}`}>{PHONE_SHOWN}</a> from the phone number you sign in with. Within 30 days we remove your
        sign-in, the phones registered for notifications and your saved sessions. Signing out on the app removes that
        phone from notifications straight away.</p>
      <p>Your child's school records (fees paid, receipts, results) belong to the school and stay with it, because the
        school must keep financial and academic records by law. Ask the school if you want your contact details there
        changed or removed.</p>
    </Doc>
  );
}

export function Terms() {
  return (
    <Doc title="Terms of service">
      <p>These terms are between {COMPANY} and the school that opens an ElimuBora account. By opening the account, the
        person doing so confirms they may agree to them for the school.</p>

      <h2>The service</h2>
      <p>ElimuBora is a school management system used in a web browser and on phones. {COMPANY} runs it, keeps it up to
        date and looks after its security and backups.</p>

      <h2>Plans and payment</h2>
      <ul>
        <li>A new school gets every feature free for 30 days. After that it is on the plan it chose.</li>
        <li>Core costs KES 100 and Complete KES 180 per active learner per term. A school that pays three terms at once gets 10% off those terms. The Free plan costs nothing. Prices are
          shown on the website and on each invoice.</li>
        <li>{COMPANY} invoices once a term. An invoice is due within 30 days. If it is still unpaid 14 days after that,
          staff accounts become read-only until it is paid. Parents, learners and M-Pesa fee payments are never blocked,
          and the school can always download its data.</li>
        <li>Money paid ahead is kept as credit for the next invoice, and {COMPANY} refunds unused credit when a school
          leaves.</li>
        <li>SMS are charged at the rate shown in the app.</li>
      </ul>

      <h2>School fees</h2>
      <p>Parents pay fees to the school's own M-Pesa paybill or bank account. {COMPANY} never receives or holds school
        fees.</p>

      <h2>The school's responsibilities</h2>
      <ul>
        <li>Keep its sign-in details private and remove access for people who leave.</li>
        <li>Collect personal data lawfully, with parents' consent for learners' data, and keep it accurate.</li>
        <li>Check figures before relying on them for statutory returns. ElimuBora prepares them; the school submits them.</li>
        <li>Not use ElimuBora to send unwanted messages or for anything unlawful.</li>
      </ul>

      <h2>Your data</h2>
      <p>The school's data belongs to the school. {COMPANY} handles it as described in the <Link to="/privacy">privacy
        policy</Link>, as the school's data processor.</p>

      <h2>Availability and support</h2>
      <p>{COMPANY} works to keep ElimuBora available at all times, with backups every night and planned maintenance
        outside school hours where possible, but cannot promise it will never be interrupted. Support is by phone and
        WhatsApp on {PHONE_SHOWN}.</p>

      <h2>Liability</h2>
      <p>{COMPANY} is not liable for indirect losses. Its total liability to a school in any year is limited to what the
        school paid {COMPANY} in that year. Nothing here limits liability that the law does not allow to be limited.</p>

      <h2>Leaving</h2>
      <p>A school can stop at any time. It pays for the current term and receives a full copy of its data. {COMPANY} may
        close an account that stays unpaid or breaks these terms, after giving notice.</p>

      <h2>Changes and law</h2>
      <p>{COMPANY} will tell schools about important changes to these terms at least 30 days before they apply. These
        terms are governed by the laws of Kenya.</p>
    </Doc>
  );
}
