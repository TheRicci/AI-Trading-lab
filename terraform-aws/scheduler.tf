# ── Scraper schedules ────────────────────────────────────────────────
# Fed scraper: every 2 hours during US market hours in America/New_York (Mon-Fri)
resource "aws_scheduler_schedule" "fed_scraper" {
  name       = "fed-scraper-schedule"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(0 7,9,11,13,15 ? * MON-FRI *)"
  schedule_expression_timezone = "America/New_York"

  target {
    arn      = aws_lambda_function.fed_scraper.arn
    role_arn = aws_iam_role.scheduler_exec.arn

    input = jsonencode({ source = "scheduled" })
  }
}

resource "aws_lambda_permission" "fed_scraper_scheduler" {
  statement_id  = "AllowScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fed_scraper.function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.fed_scraper.arn
}

# Flow scraper: every 15 minutes across US market hours (09:00-16:45 ET Mon-Fri)
# to power the live feed & morning/close bot runs.
resource "aws_scheduler_schedule" "flow_scraper" {
  name       = "flow-scraper-schedule"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(0,15,30,45 9-16 ? * MON-FRI *)"
  schedule_expression_timezone = "America/New_York"

  target {
    arn      = aws_lambda_function.flow_scraper.arn
    role_arn = aws_iam_role.scheduler_exec.arn

    input = jsonencode({ source = "scheduled" })
  }
}

resource "aws_lambda_permission" "flow_scraper_scheduler" {
  statement_id  = "AllowScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.flow_scraper.function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.flow_scraper.arn
}

# ── Bot open-session (morning) schedules ─────────────────────────────
# Runs at 10:20+ AM ET (America/New_York), right after the 09:00 ET fed-scraper
# and 10:00/10:15 ET flow-scraper finish so live morning quotes and options
# flow are available year-round across both DST and standard time.
resource "aws_scheduler_schedule" "bot_open" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "open") }

  name       = "bot-open-${replace(each.key, "_", "-")}"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(${20 + each.value.schedule_offset_minutes} 10 ? * MON-FRI *)"
  schedule_expression_timezone = "America/New_York"

  target {
    arn      = aws_lambda_function.bot[each.key].arn
    role_arn = aws_iam_role.scheduler_exec.arn

    input = jsonencode({ session = "open" })
  }
}

resource "aws_lambda_permission" "bot_open_scheduler" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "open") }

  statement_id  = "AllowOpenScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.bot[each.key].function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.bot_open[each.key].arn
}

# ── Bot close-session schedules ──────────────────────────────────────
# Runs at 15:30+ ET (America/New_York, 30m before close) using schedule_offset_minutes
# (Gemini: 0/6/12 min -> 15:30/36/42 ET; Groq conf bots: +2 min -> 15:32 ET).
resource "aws_scheduler_schedule" "bot_close" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "close") }

  name       = "bot-close-${replace(each.key, "_", "-")}"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(${30 + each.value.schedule_offset_minutes} 15 ? * MON-FRI *)"
  schedule_expression_timezone = "America/New_York"

  target {
    arn      = aws_lambda_function.bot[each.key].arn
    role_arn = aws_iam_role.scheduler_exec.arn

    input = jsonencode({ session = "close" })
  }
}

resource "aws_lambda_permission" "bot_close_scheduler" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "close") }

  statement_id  = "AllowCloseScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.bot[each.key].function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.bot_close[each.key].arn
}
