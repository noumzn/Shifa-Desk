from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Shifa Desk"
    clinic_name: str = "Demo Clinic"
    llm_model: str = "anthropic:claude-sonnet-4-6"
    database_url: str = "sqlite:///shifa.db"
    emergency_number: str = "1122"
    default_country_code: str = "+92"

    # Reminders: hours before the appointment.
    reminder_hours: tuple[int, ...] = (48, 3)
    reminder_poll_seconds: int = 60

    # Auth. Empty SECRET_KEY = random per run (logins reset on restart). Set it in production.
    secret_key: str = ""
    staff_password: str = ""      # empty = staff dashboard disabled
    otp_ttl_seconds: int = 300
    otp_max_attempts: int = 5
    otp_max_sends_per_10min: int = 3
    session_hours: int = 12
    dev_show_otp: bool = False    # DEV ONLY: returns the OTP in the API response so you can test without SMS


settings = Settings()
