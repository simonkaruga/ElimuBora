import { Link } from "react-router-dom";
import { has, useAuth } from "../auth";
import { Card } from "./ui";
import { ReactNode } from "react";

const FEATURES: Record<string, { name: string; plan: string }> = {
  fees: { name: "Fees, invoices and M-Pesa", plan: "Core" },
  messaging: { name: "SMS and WhatsApp messages", plan: "Core" },
  exam_analysis: { name: "Exam analysis", plan: "Core" },
  insights: { name: "Ask the data, early warnings and trends", plan: "Core" },
  learning: { name: "Homework and quizzes", plan: "Core" },
  timetable: { name: "Timetables", plan: "Core" },
  assistant: { name: "The parent assistant", plan: "Core" },
  accounting: { name: "Accounting, expenses and bank reconciliation", plan: "Complete" },
  hr: { name: "Staff records, leave and payroll", plan: "Complete" },
  compliance: { name: "Capitation and the KEMIS register", plan: "Complete" },
  operations: { name: "Transport, boarding, library, stores and pocket money", plan: "Complete" },
  branches: { name: "Branches and the group view", plan: "Complete" },
};

/** Shown in place of a screen the school's plan does not include. */
export function Upgrade({ feature }: { feature: string }) {
  const { me } = useAuth();
  const f = FEATURES[feature];
  return (
    <Card>
      <div className="stack" style={{ maxWidth: 520 }}>
        <h2 style={{ margin: 0 }}>{f.name}</h2>
        <p className="muted" style={{ margin: 0 }}>This is part of the {f.plan} plan. Anything you entered here before is kept, and is always in your data export.</p>
        {me?.active.role === "director"
          ? <Link className="btn primary" style={{ alignSelf: "flex-start" }} to="/setup?tab=subscription">See plans</Link>
          : <p className="muted small" style={{ margin: 0 }}>Your school's director can change the plan.</p>}
      </div>
    </Card>
  );
}

export function Gate({ feature, children }: { feature: string; children: ReactNode }) {
  const { me } = useAuth();
  return has(me, feature) ? <>{children}</> : <Upgrade feature={feature} />;
}
