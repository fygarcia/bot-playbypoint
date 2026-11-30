# Booking steps (what the bot automates)

The original manual procedure, written generically. Your own values live in config.toml.

1. Sign in at `https://app.playbypoint.com/users/sign_in`.
2. At the booking time (club time, e.g. 00:01) on each run day, open the program page
   (`[[programs]].url`), e.g. a "Morning Open Play" program.
3. Click the pop-up button **BOOK THIS OPEN PLAY** (`club.book_button_text`).
4. Select the player (`account.player_name`) -> **Next**.
5. Select the date card `days_ahead` days after today (one session per date) -> **Next**.
6. Checkout: if every **Total charged** is `$0.00` (`safety.max_charge`) and exactly one
   session is selected -> **CONFIRM**. Otherwise stop (ABORT_UNSAFE).

Example rule (days_ahead = 2): Sat/Sun/Mon/Tue/Wed runs book the weekday morning program
two days later; the Thursday run books the weekend program for Saturday; Friday does nothing.
