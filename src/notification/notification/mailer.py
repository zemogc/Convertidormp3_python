import smtplib
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid, parseaddr
from html import escape

from .config import Config


def utcnow() -> datetime:
    return datetime.now(UTC)


def build_message(config: Config, to: str, job_id: str, output_name: str) -> EmailMessage:
    link = f"{config.public_url}/#job-{job_id}"
    msg = EmailMessage()
    msg["Subject"] = f"Tu audio esta listo: {output_name}"
    msg["From"] = config.mail_from
    msg["To"] = to
    # Date y Message-ID son obligatorios (RFC 5322); sin ellos el aviso llega sin fecha o
    # se ordena por la hora de llegada, y los filtros antispam lo penalizan.
    msg["Date"] = format_datetime(utcnow())
    dominio = parseaddr(config.mail_from)[1].rpartition("@")[2] or "convertidor.local"
    msg["Message-ID"] = make_msgid(domain=dominio)
    msg.set_content(
        f"Hola,\n\nTerminamos de convertir tu archivo. Ya puedes descargar "
        f"{output_name} desde:\n\n{link}\n\nID del trabajo: {job_id}\n"
    )
    msg.add_alternative(
        f"""<p>Hola,</p>
<p>Terminamos de convertir tu archivo. Ya puedes descargar
<strong>{escape(output_name)}</strong>.</p>
<p><a href="{escape(link)}">Abrir el convertidor</a></p>
<p style="color:#888;font-size:12px">ID del trabajo: {escape(job_id)}</p>""",
        subtype="html",
    )
    return msg


def send(config: Config, msg: EmailMessage) -> None:
    smtp = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=15)
    try:
        if config.smtp_starttls:
            smtp.starttls()
        if config.smtp_user:
            smtp.login(config.smtp_user, config.smtp_password or "")
        smtp.send_message(msg)
    except BaseException:
        smtp.close()
        raise
    # El mensaje ya fue aceptado: un error al cerrar la sesion (QUIT sin 221, corte) no debe
    # provocar un reintento, que enviaria el email por duplicado. (El "with" de smtplib lanza
    # SMTPResponseException si QUIT no responde 221.)
    try:
        smtp.quit()
    except (smtplib.SMTPException, OSError):
        smtp.close()
