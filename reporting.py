from collections import defaultdict
from .database import all_rows, one

CRITERIA = ["argument", "rebuttal", "delivery", "structure", "teamwork", "time_rules"]
LABELS = ["کیفیت استدلال", "پاسخگویی", "بیان و متقاعدسازی", "انسجام", "همکاری تیمی", "مدیریت زمان و قوانین"]


def create_report_data(debate_id):
    debate = one("SELECT * FROM debates WHERE id=?", (debate_id,))
    if not debate:
        raise ValueError("مناظره پیدا نشد")
    scores = all_rows("SELECT * FROM scores WHERE debate_id=? ORDER BY judge_id,team", (debate_id,))
    users = all_rows("SELECT u.id,u.display_name,u.role,a.team,a.role_name FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=?", (debate_id,))
    reviews = all_rows("SELECT * FROM judge_reviews WHERE debate_id=? ORDER BY judge_id,id", (debate_id,))
    judge_ids = all_rows("SELECT u.id FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND u.role='judge' ORDER BY u.id", (debate_id,))
    judge_labels = {row["id"]: index for index, row in enumerate(judge_ids, 1)}
    gray = all_rows("SELECT g.*,u.display_name FROM gray_reviews g JOIN users u ON u.id=g.user_id WHERE g.debate_id=?", (debate_id,))
    votes = all_rows("SELECT vote_type,choice,COUNT(*) AS total FROM votes WHERE debate_id=? GROUP BY vote_type,choice", (debate_id,))
    speaker_names = {str(row["id"]): row["display_name"] for row in all_rows("SELECT u.id,u.display_name FROM users u JOIN assignments a ON a.user_id=u.id WHERE a.debate_id=? AND a.role_name IS NOT NULL", (debate_id,))}
    grouped = defaultdict(list)
    for score in scores:
        grouped[score["team"]].append(score)
    team_data = {}
    for team in range(1, 5):
        rows = grouped[team]
        if not rows:
            team_data[team] = {"average": None, "criteria": [], "judges": []}
            continue
        avg = sum(sum(row[key] for key in CRITERIA) for row in rows) / len(rows)
        criteria = [sum(row[key] for row in rows) / len(rows) for key in CRITERIA]
        team_data[team] = {"average": round(avg, 2), "criteria": [round(x, 2) for x in criteria], "judges": rows}
    ranking = sorted([(team, data["average"]) for team, data in team_data.items() if data["average"] is not None], key=lambda item: (-item[1], -(team_data[item[0]]["criteria"][0] if team_data[item[0]]["criteria"] else 0), -(team_data[item[0]]["criteria"][1] if team_data[item[0]]["criteria"] else 0)))
    return debate, users, reviews, gray, votes, team_data, ranking, judge_labels, speaker_names


def format_report(debate_id):
    debate, users, reviews, gray, votes, team_data, ranking, judge_labels, speaker_names = create_report_data(debate_id)
    lines = [f"گزارش نهایی مناظره شماره {debate_id}", f"موضوع: {debate['topic']}", "", "نتایج رسمی هیئت داوری"]
    for rank, (team, average) in enumerate(ranking, 1):
        lines.append(f"رتبه {rank}: تیم {team} ـ میانگین {average} از ۱۰۰")
        details = team_data[team]
        for label, value in zip(LABELS, details["criteria"]):
            lines.append(f"  {label}: {value}")
        for row in details["judges"]:
            lines.append(f"  داور {judge_labels.get(row['judge_id'], '؟')}: {sum(row[key] for key in CRITERIA):.2f} از ۱۰۰ | نظر: {row['note'] or 'ثبت نشده'}")
    lines.extend(["", "تحلیل صوتی داوران"])
    for review in reviews:
        lines.append(f"داور {judge_labels.get(review['judge_id'], '؟')} ـ متن: {review['transcript'] or 'ثبت نشده'}")
        lines.append(f"تحلیل AI: {review['analysis'] or 'ثبت نشده'}")
    lines.extend(["", "بازخورد گروه‌های خاکستری"])
    for review in gray:
        lines.append(f"{review['display_name']}: {review['transcript'] or 'صوت دریافت شد؛ متن موجود نیست.'}")
    lines.extend(["", "نتیجه نظرسنجی گروه‌های خاکستری"])
    for vote in votes:
        if vote["vote_type"] == "team":
            choice = f"تیم {vote['choice']}"
            label = "بهترین گروه"
        else:
            choice = speaker_names.get(str(vote["choice"]), "مناظره‌کننده نامشخص")
            label = "بهترین مناظره‌کننده"
        lines.append(f"{label} ـ {choice}: {vote['total']} رأی")
    if len(ranking) >= 2 and ranking[0][1] == ranking[1][1]:
        lines.append("توجه: تساوی امتیاز نهایی؛ برای تعیین برنده باید ابتدا امتیاز کیفیت استدلال و سپس پاسخگویی مقایسه شود.")
    return "\n".join(lines)
