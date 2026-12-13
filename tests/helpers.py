from creditdesk import services as svc
from creditdesk.models import Flag
from creditdesk.samples import SAMPLES, client_answers, render_report_pdf


def ingest(ctx, idx=0, retain=True):
    s = SAMPLES[idx]
    c = svc.create_client(ctx, s["name"], s["email"], s["phone"])
    rep = svc.ingest_report(ctx, c, f"{s['report_id']}.pdf", render_report_pdf(s), client_answers(s), retain)
    ctx.db.commit()
    return c, rep


def flag(ctx, client, rule_id):
    return svc.q(ctx, Flag).filter(Flag.client_id == client.id, Flag.rule_id == rule_id).first()


def confirmed_flag(ctx, client, rule_id, statement="I closed this card and paid it down in 2023."):
    f = flag(ctx, client, rule_id)
    svc.review_flag(ctx, f, "confirmed", "Saw the client's closing letter.", statement)
    return f
