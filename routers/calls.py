from urllib.parse import parse_qs

from fastapi import APIRouter, Request, Response
from twilio.twiml.voice_response import Connect, VoiceResponse

from config import settings


router = APIRouter(tags=["calls"])


@router.post("/incoming-call")
async def incoming_call(request: Request) -> Response:
    body = (await request.body()).decode("utf-8")
    form = parse_qs(body)
    call_sid = form.get("CallSid", [""])[0]
    caller_phone = form.get("From", [""])[0]

    response = VoiceResponse()
    if settings.twilio_greeting_enabled and settings.greeting:
        say_kwargs = {"language": settings.twilio_greeting_language}
        if settings.twilio_greeting_voice:
            say_kwargs["voice"] = settings.twilio_greeting_voice
        response.say(settings.greeting, **say_kwargs)

    connect = Connect()
    stream = connect.stream(url=settings.media_stream_url)
    if call_sid:
        stream.parameter(name="callSid", value=call_sid)
    if caller_phone:
        stream.parameter(name="callerPhone", value=caller_phone)
    response.append(connect)

    return Response(content=str(response), media_type="application/xml")
