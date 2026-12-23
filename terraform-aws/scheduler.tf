# ── Scraper schedules ────────────────────────────────────────────────
# Fed scraper: 06:50, 09:50 (T-10m before Open Fed/Conf bots), 12:50 ET
# plus dedicated 15:20 ET pre-close rule (T-10m before 15:30 ET Close bots).
resource "aws_scheduler_schedule" "fed_scraper" {
  name       = "fed-scraper-schedule"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(50 6,9,12 ? * MON-FRI *)"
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

resource "aws_scheduler_schedule" "fed_scraper_preclose" {
  name       = "fed-scraper-preclose-schedule"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(20 15 ? * MON-FRI *)"
  schedule_expression_timezone = "America/New_York"

  target {
    arn      = aws_lambda_function.fed_scraper.arn
    role_arn = aws_iam_role.scheduler_exec.arn

    input = jsonencode({ source = "scheduled-preclose" })
  }
}

resource "aws_lambda_permission" "fed_scraper_preclose_scheduler" {
  statement_id  = "AllowPrecloseScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fed_scraper.function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.fed_scraper_preclose.arn
}

# Flow scraper: every 15 minutes across US market hours, offset to :05/:20/:35/:50 ET.
# OPRA data is ~16m delayed (alpaca_latest_window uses now-16m), so the 09:50 run
# is the first live write of the day (09:34 cutoff). Earlier 09:05/20/35 runs are
# cheap no-ops. Morning/close bots start at 10:10+ / 15:36+ ET to give the first
# scrape time to finish and to avoid racing the following scrape.
resource "aws_scheduler_schedule" "flow_scraper" {
  name       = "flow-scraper-schedule"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(5,20,35,50 9-16 ? * MON-FRI *)"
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
# Runs at 10:10+ AM ET (America/New_York), after the 08:50 ET fed-scraper and
# the first live 09:50 ET flow-scraper have finished so live morning quotes and
# options flow are available year-round across both DST and standard time.
resource "aws_scheduler_schedule" "bot_open" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "open") }

  name       = "bot-open-${replace(each.key, "_", "-")}"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = coalesce(each.value.open_cron_et, "cron(${10 + each.value.schedule_offset_minutes} 10 ? * MON-FRI *)")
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

# ── Bot mid-day schedules (e.g. Short-DTE 3x/day bots) ───────────────
resource "aws_scheduler_schedule" "bot_mid" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "mid") && v.mid_cron_et != null }

  name       = "bot-mid-${replace(each.key, "_", "-")}"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = each.value.mid_cron_et
  schedule_expression_timezone = "America/New_York"

  target {
    arn      = aws_lambda_function.bot[each.key].arn
    role_arn = aws_iam_role.scheduler_exec.arn

    input = jsonencode({ session = "mid" })
  }
}

resource "aws_lambda_permission" "bot_mid_scheduler" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "mid") && v.mid_cron_et != null }

  statement_id  = "AllowMidScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.bot[each.key].function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.bot_mid[each.key].arn
}

# ── Bot close-session schedules ──────────────────────────────────────
# Runs at 15:36+ ET (or per-bot close_cron_et override) in America/New_York.
# Offset a few minutes past the 15:30-15:35 window so the 15:35 flow scrape
# does not race the close bots.
resource "aws_scheduler_schedule" "bot_close" {
  for_each = { for k, v in var.bots : k => v if contains(v.allowed_sessions, "close") }

  name       = "bot-close-${replace(each.key, "_", "-")}"
  group_name = "default"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = coalesce(each.value.close_cron_et, "cron(${36 + each.value.schedule_offset_minutes} 15 ? * MON-FRI *)")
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
