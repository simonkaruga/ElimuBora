/** Guides for school owners, bursars and heads: plain answers to the questions they search for and ask AI tools.
 * Each starts with the short answer, then the detail. The slugs are listed in the API's sitemap
 * (backend/app/routers/marketing.py, GUIDES); a test checks the two lists match. Update `updated` when a guide changes. */

export type Section = { h: string; p?: string[]; list?: string[]; steps?: string[]; table?: { head: string[]; rows: string[][] }; note?: string };
export type Guide = {
  slug: string;
  title: string;
  description: string;
  updated: string; // YYYY-MM-DD
  answer: string; // the short answer, shown first
  sections: Section[];
  faq: [string, string][];
};

export const AUTHOR = "Avinaya Solutions Ltd";

export const GUIDES: Guide[] = [
  {
    slug: "match-mpesa-school-fees",
    title: "How to match M-Pesa school fee payments to learners automatically",
    description: "How Kenyan schools can match every M-Pesa paybill or till payment to the right learner's statement, send receipts by SMS and stop typing payments in by hand.",
    updated: "2026-12-21",
    answer: "Ask parents to pay to the school's paybill with the learner's admission number as the account number. A school system connected to Safaricom's M-Pesa API receives each payment within seconds, finds the learner by that number, posts the money to their fee statement and sends the parent a receipt by SMS. Payments with a wrong or missing account number wait in one list for the bursar, with the likely learners suggested.",
    sections: [
      {
        h: "Why do schools struggle to match M-Pesa payments?",
        p: ["Most schools receive fees through a paybill or till, then a bursar reads the M-Pesa statement line by line and types each payment against a learner. Parents type the account number in many ways: the child's name, \"fees\", a class, or a sibling's number. One term of a 500-learner school can mean several thousand payments to match by hand, and mistakes show up as wrong balances and angry calls."],
      },
      {
        h: "What do you need to match payments automatically?",
        list: [
          "A paybill (or till) in the school's own name, so the money goes straight to the school's bank account.",
          "Access to Safaricom's Daraja API for that paybill, so each payment is sent to the school system as it happens (confirmation and validation addresses).",
          "One clear rule for parents: the account number is the learner's admission number.",
          "A school system that keeps a fee statement for every learner and can send SMS receipts.",
        ],
      },
      {
        h: "How does automatic matching work, step by step?",
        steps: [
          "The parent pays from their phone (paybill, till, or an STK push prompt sent from the school system).",
          "Safaricom sends the payment details to the school system within seconds: amount, M-Pesa code, phone and account number.",
          "The system looks up the admission number. If it matches one learner, the payment is posted to that learner's statement.",
          "The parent receives an SMS receipt with the new balance.",
          "If the account number matches nobody, the payment waits in an exceptions list, with learners suggested from the payer's phone number and past payments. The bursar assigns it with one click.",
        ],
      },
      {
        h: "What about payments with a wrong account number?",
        p: ["They will always happen. The goal is that they wait in one place instead of hiding inside a bank statement. A good system suggests the likely learner from the phone number that paid before, so most exceptions take seconds. Each school's money still goes directly to the school; the system only records it."],
      },
      {
        h: "How do parents pay without remembering the paybill?",
        p: ["An STK push sends a payment prompt straight to the parent's phone: they only enter their M-Pesa PIN, and the payment already carries the right learner. Parents can start it from a parent page or app that shows the balance."],
      },
      {
        h: "How ElimuBora does it",
        p: ["ElimuBora connects to the school's own paybill or till, matches payments by admission number, sends SMS receipts, keeps unmatched payments in an exceptions list with suggested learners, and lets parents pay by STK push from the parent app. Bank and eCitizen payments can be imported and matched the same way."],
      },
    ],
    faq: [
      ["Does the money pass through the software company?", "It should not. With ElimuBora the money goes from the parent to the school's own paybill and bank account; the system only receives a record of each payment."],
      ["Can we keep our existing paybill number?", "Yes. Parents keep paying the same number; only the account number rule changes to the admission number."],
      ["What if a parent pays for two children at once?", "The bursar can split one payment across siblings from the exceptions list, and each child's statement shows its share."],
      ["How quickly does the parent get a receipt?", "Usually within seconds of the payment, by SMS, once the payment is matched."],
    ],
  },
  {
    slug: "cbe-report-cards",
    title: "CBE report cards: rubrics, performance levels and comments made simple",
    description: "How Kenyan schools can record CBE (CBC) assessment by strand, use the four performance levels and produce report cards for pre-primary, primary and junior school without retyping.",
    updated: "2026-12-21",
    answer: "Record each learner's assessment per learning area and strand on the four performance levels (Exceeding, Meeting, Approaching and Below Expectations), and let the system put the report card together: levels per learning area, a summary, attendance and teacher comments. Teachers enter marks once, on a phone or computer, and the head reviews and releases the cards to parents.",
    sections: [
      {
        h: "What are the CBE performance levels?",
        table: {
          head: ["Level", "Meaning"],
          rows: [
            ["EE: Exceeding Expectations", "The learner does more than the learning outcome asks"],
            ["ME: Meeting Expectations", "The learner achieves the learning outcome"],
            ["AE: Approaching Expectations", "The learner is close but needs some support"],
            ["BE: Below Expectations", "The learner needs a lot of support"],
          ],
        },
        p: ["Many schools also use a numeric scale inside each level for finer reporting. Use the version your school and the curriculum guidelines require; a school system should let you set it once."],
      },
      {
        h: "Why do CBE report cards take so long by hand?",
        p: ["Every learner has several learning areas, each with strands and sub-strands, assessed more than once a term. Copying levels from mark books into a word processor, then adding comments and attendance, takes teachers days at the end of each term."],
      },
      {
        h: "How do you produce report cards without retyping?",
        steps: [
          "Set up learning areas and strands for each grade once, from the curriculum.",
          "Teachers record assessments as they happen, per strand, on the four levels. A phone works, even without a signal, if the system saves offline.",
          "The system summarises each learning area for the term and adds attendance.",
          "Teachers add or edit comments; the system can draft them from the levels for the teacher to check.",
          "The head reviews and releases the cards. Parents see them on their phone; printing stays optional.",
        ],
      },
      {
        h: "What about schools still running 8-4-4 classes?",
        p: ["Schools with both systems need marks, grades and mean scores for 8-4-4 classes alongside CBE rubrics for the others. A school system should keep both side by side, so one school does not need two tools."],
      },
      {
        h: "How ElimuBora does it",
        p: ["ElimuBora keeps CBE rubrics by learning area and strand for pre-primary, primary and junior school, works offline on teachers' phones, drafts comments for teachers to check, and releases report cards to the parent app. 8-4-4 exams with mean grades and analysis run in the same system."],
      },
    ],
    faq: [
      ["Can parents see report cards on their phone?", "Yes. Once the head releases them, parents open them in the parent app or the parent page in any phone browser."],
      ["Do teachers need a computer?", "No. Teachers can record assessment on a phone, and the work is kept on the phone and sent when the connection returns."],
      ["Can we print report cards?", "Yes. Each card can be printed or saved as a PDF, one learner or a whole class at a time."],
    ],
  },
  {
    slug: "kemis-ready-records",
    title: "Keeping learner records ready for KEMIS and capitation",
    description: "What Kenyan schools need in each learner's record to report to the Ministry of Education's KEMIS and to follow up on capitation, and how to keep it complete all year.",
    updated: "2026-12-21",
    answer: "Keep every learner's record complete all year, not only at reporting time: full name as on the birth certificate, date of birth, gender, grade, admission number, UPI and, where they apply, the birth certificate number and assessment number. A school system that flags missing details and exports the register in one step turns KEMIS reporting from a week of chasing into a short check.",
    sections: [
      {
        h: "What is KEMIS?",
        p: ["KEMIS is the Kenya Education Management Information System, the Ministry of Education's system for learner and school data. Learner numbers reported there feed decisions such as capitation, so incomplete or wrong records can cost a school money."],
      },
      {
        h: "Which details should every learner record have?",
        list: [
          "Full name exactly as on the birth certificate",
          "Date of birth and gender",
          "Current grade and stream",
          "The school's admission number",
          "UPI (Unique Personal Identifier)",
          "Birth certificate number, and the assessment number where the learner has one",
          "Special needs, where they apply, recorded with care and seen only by those who need to",
        ],
      },
      {
        h: "Why does it matter for capitation?",
        p: ["Capitation is calculated from the learners the government has on record. Learners missing a UPI or with wrong details may not be counted. Tracking what was expected against what was received, term by term, shows a school exactly what it is still owed."],
      },
      {
        h: "How do you keep records ready all year?",
        steps: [
          "Capture the full details at admission, not later.",
          "Run a monthly check for learners missing a UPI, birth certificate number or date of birth.",
          "Update records the same day a learner transfers in or out.",
          "Before reporting, export the register and check the counts per grade against the class lists.",
        ],
      },
      {
        h: "How ElimuBora does it",
        p: ["ElimuBora keeps UPI, assessment and birth certificate numbers on each learner, lists learners with missing details, exports the register for KEMIS, and tracks capitation expected against received per term and vote head. Only the people whose job needs it can open the register."],
      },
    ],
    faq: [
      ["Does ElimuBora upload to KEMIS directly?", "No. ElimuBora prepares and exports the register so the school can report with clean data; the school submits it through the Ministry's own system."],
      ["Who can see learners' personal details?", "Only staff whose role needs them, such as the head, deputy and the office. Every change is recorded in an activity log."],
    ],
  },
  {
    slug: "school-payroll-kenya",
    title: "School payroll in Kenya: PAYE, NSSF, SHIF and the housing levy",
    description: "How Kenyan schools calculate staff pay: PAYE bands and personal relief, NSSF tiers, SHIF at 2.75% and the 1.5% Affordable Housing Levy, with a worked example.",
    updated: "2026-12-21",
    answer: "From gross pay, deduct NSSF (6% of pensionable pay up to the upper earnings limit), SHIF (2.75% of gross, at least KES 300) and the Affordable Housing Levy (1.5% of gross). These three are deducted before tax. Then apply the PAYE bands to what remains and subtract the personal relief of KES 2,400 a month. The employer adds its own NSSF and housing levy contributions.",
    sections: [
      {
        h: "What are the monthly PAYE bands?",
        table: {
          head: ["Monthly taxable pay (KES)", "Rate"],
          rows: [["First 24,000", "10%"], ["Next 8,333 (24,001 to 32,333)", "25%"], ["32,334 to 500,000", "30%"], ["500,001 to 800,000", "32.5%"], ["Above 800,000", "35%"]],
        },
        p: ["Personal relief of KES 2,400 a month is subtracted from the tax."],
      },
      {
        h: "What are the other deductions?",
        table: {
          head: ["Deduction", "Employee", "Employer"],
          rows: [
            ["NSSF (from February 2026)", "6% of pensionable pay up to KES 108,000 (Tier I up to 9,000, Tier II from 9,001 to 108,000)", "The same amount"],
            ["SHIF", "2.75% of gross pay, at least KES 300", "None"],
            ["Affordable Housing Levy", "1.5% of gross pay", "1.5% of gross pay"],
          ],
        },
        note: "These are the rates as of the date at the top of this guide. Rates change with new laws and budgets: check KRA, NSSF and SHA before relying on them.",
      },
      {
        h: "A worked example: a teacher earning KES 50,000",
        table: {
          head: ["Item", "KES"],
          rows: [
            ["Gross pay", "50,000"],
            ["NSSF: Tier I (6% of 9,000) + Tier II (6% of 41,000)", "3,000"],
            ["SHIF: 2.75% of 50,000", "1,375"],
            ["Housing levy: 1.5% of 50,000", "750"],
            ["Taxable pay: 50,000 − 3,000 − 1,375 − 750", "44,875"],
            ["Tax: 2,400 + 2,083.25 + 3,762.60", "8,245.85"],
            ["Less personal relief", "−2,400"],
            ["PAYE", "5,845.85"],
            ["Net pay: 50,000 − 3,000 − 1,375 − 750 − 5,845.85", "39,029.15"],
          ],
        },
        p: ["Tax on 44,875: 10% of the first 24,000 (2,400), 25% of the next 8,333 (2,083.25), and 30% of the remaining 12,542 (3,762.60). Other deductions such as loans or SACCO contributions come off after tax."],
      },
      {
        h: "When are the returns due?",
        p: ["PAYE, the housing levy, NSSF and SHIF are generally due by the 9th of the following month. Check each body's current deadline, since late payment attracts penalties."],
      },
      {
        h: "How ElimuBora does it",
        p: ["ElimuBora's payroll applies these rates by date, so a rate change applies from the right month, shows every deduction on the payslip, can pay salaries to staff phones by M-Pesa, and posts the payroll to the school's books. Staff see their own payslips on their phone."],
      },
    ],
    faq: [
      ["Are SHIF and the housing levy deducted before PAYE?", "Yes. Since the December 2024 tax changes, SHIF and the Affordable Housing Levy are deducted from pay before PAYE is calculated, like NSSF."],
      ["Does a school pay SHIF for its staff?", "The employee contribution of 2.75% is deducted from pay; there is no matching employer SHIF contribution."],
      ["What happens when the rates change?", "In ElimuBora the new rates take effect from their start date, and earlier payslips keep the rates that applied then."],
    ],
  },
  {
    slug: "move-school-from-excel",
    title: "Moving a school from Excel to a school management system",
    description: "A step-by-step plan for Kenyan schools moving learner lists, fee balances and staff from Excel or an old system to a school management system in a day, without losing records.",
    updated: "2026-12-21",
    answer: "Most schools can move in a day. Import the learner list from Excel, add the term's fee structure, bring in each learner's opening balance, add staff with their own logins, then tell parents the paybill and account number rule. Keep the old files read-only for a term, and compare balances for a sample of learners before switching fully.",
    sections: [
      {
        h: "What should you prepare before moving?",
        list: [
          "One Excel sheet of learners: admission number, full name, gender, date of birth, grade and stream, and a parent's name and phone.",
          "Each learner's fee balance at the date you switch (positive if they owe, negative if they paid ahead).",
          "This term's fee structure per grade, with vote heads if you use them.",
          "A list of staff with their roles and phone numbers.",
        ],
      },
      {
        h: "What is the order of the move?",
        steps: [
          "Set up the school: name, logo, terms and grades.",
          "Import learners from Excel and fix the rows the import flags.",
          "Add the fee structure and bill the term.",
          "Import opening balances, then check ten learners' balances against the old records.",
          "Add staff; each person gets their own login and sees only what their role needs.",
          "Tell parents: the paybill, and the admission number as the account number.",
        ],
      },
      {
        h: "How do you avoid losing records?",
        p: ["Do not delete the old files. Keep them read-only for at least a term. Switch at a clean point, such as the start of a term or the start of a month, so balances are easy to check. Make sure the new system lets you download all your data at any time, so you are never locked in."],
      },
      {
        h: "How ElimuBora does it",
        p: ["ElimuBora imports learners and opening balances from Excel, starts every school with 30 days of every feature, and its team helps move learner lists and balances from an old system. A school administrator can download all its data as one file at any time."],
      },
    ],
    faq: [
      ["How long does it take?", "Most schools are running the same day; a large school with several branches may take a few days to check balances."],
      ["Do we pay to move?", "There is no set-up fee. The team helps move learner lists and opening balances."],
      ["What if we have records in an old system, not Excel?", "Export them to Excel or CSV from the old system; the team can help map the columns."],
    ],
  },
];

export const guide = (slug: string) => GUIDES.find((g) => g.slug === slug);
