import datetime
import hashlib
import re
import os
import threading
import time
from django.conf import settings
from django.template.loader import render_to_string
from django.contrib.sites.shortcuts import get_current_site
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMessage
from django.utils.text import slugify
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail


def secure_hash_filename(instance, filename):
    """
    Generate a SHA-256 hashed filename for secure uploads.
    """
    ext = os.path.splitext(filename)[1].lower()
    user_id = getattr(getattr(instance, 'user', None), 'id', 0) if instance else 0
    timestamp = str(int(time.time()))
    hash_input = f"{filename}_{user_id}_{timestamp}"
    hash_digest = hashlib.sha256(hash_input.encode()).hexdigest()[:32]
    return f"{hash_digest}{ext}"

def users_id_generator(user_id):
    current_datetime = datetime.datetime.now().strftime('%Y%m%d%H%M%S')#202212281059
    users_id = current_datetime + str(user_id)
    print(users_id)
    return users_id


def detectUser(user):
    if user.is_superadmin:
        redirectUrl = '/super_admin/'
        return redirectUrl
    else:
        redirectUrl = 'UserDashboard'
        return redirectUrl


def send_email_verification(request,user,mail_subject,mail_template):
    from_email = settings.DEFAULT_FROM_EMAIL
    current_site = get_current_site(request)
    message = render_to_string(mail_template,{
        'user':user,
        'domain':current_site,
        'uid':urlsafe_base64_encode(force_bytes(user.pk)),
        'token':default_token_generator.make_token(user)
    })
    to_email = user.email
    # Use threaded approach to prevent request timeout
    _send_email_threaded(to_email, mail_subject, message, from_email)
    # Return True immediately since email is being sent async
    return True


def send_notification_email(mail_subjects, mail_template, context):
    from_email = settings.DEFAULT_FROM_EMAIL
    message = render_to_string(mail_template, context)
    if isinstance(context['to_email'], str):
        to_email = [context['to_email']]
    else:
        to_email = context['to_email']
    # Use threaded approach to prevent request timeout
    for email in to_email:
        _send_email_threaded(email, mail_subjects, message, from_email)
    return True

def _send_via_sendgrid(to_email, subject, html_content, from_email):
    """Send email via Resend HTTPS API (avoids Railway SMTP port blocks)"""
    import json
    import urllib.error
    import urllib.request

    api_key = (
        os.environ.get("RESEND_API_KEY")
        or os.environ.get("EMAIL_HOST_PASSWORD")
        or getattr(settings, "RESEND_API_KEY", None)
        or getattr(settings, "EMAIL_HOST_PASSWORD", None)
    )

    if not api_key:
        print("ERROR: Resend API key not set in RESEND_API_KEY or EMAIL_HOST_PASSWORD")
        return False

    sender = (
        from_email
        or os.environ.get("DEFAULT_FROM_EMAIL")
        or getattr(settings, "DEFAULT_FROM_EMAIL", None)
    )
    if not sender:
        print("ERROR: from_email / DEFAULT_FROM_EMAIL not set")
        return False

    recipients = [to_email] if isinstance(to_email, str) else list(to_email)

    payload = {
        "from": sender,
        "to": recipients,
        "subject": subject,
        "html": html_content,
    }

    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "RailwayApp/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"Email sent via Resend API! Status: {resp.status}, Response: {body}")
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"ERROR sending email via Resend API ({e.code}): {err_body}")
        return False
    except Exception as e:
        print(f"ERROR sending email: {e}")
        return False

def _send_email_threaded(to_email, subject, html_content, from_email):
    """Run SendGrid email in background thread to avoid blocking the request"""
    def _send_in_background():
        _send_via_sendgrid(to_email, subject, html_content, from_email)

    thread = threading.Thread(target=_send_in_background, daemon=True)
    thread.start()
    # Don't wait for thread - fire and forget


# Indian States and Union Territories - for validation
INDIA_REGIONS = [
    # States (28)
    'Andhra Pradesh',
    'Arunachal Pradesh',
    'Assam',
    'Bihar',
    'Chhattisgarh',
    'Goa',
    'Gujarat',
    'Haryana',
    'Himachal Pradesh',
    'Jharkhand',
    'Karnataka',
    'Kerala',
    'Madhya Pradesh',
    'Maharashtra',
    'Manipur',
    'Meghalaya',
    'Mizoram',
    'Nagaland',
    'Odisha',
    'Punjab',
    'Rajasthan',
    'Sikkim',
    'Tamil Nadu',
    'Telangana',
    'Tripura',
    'Uttar Pradesh',
    'Uttarakhand',
    'West Bengal',
    # Union Territories (8)
    'Andaman and Nicobar Islands',
    'Chandigarh',
    'Dadra and Nagar Haveli and Daman and Diu',
    'Delhi',
    'Jammu and Kashmir',
    'Ladakh',
    'Lakshadweep',
    'Puducherry',
]


def normalize_college_name(raw_name):
    """
    Normalize college name for deduplication.
    - Convert to uppercase
    - Trim leading/trailing spaces
    - Collapse multiple spaces to single space
    - Does NOT remove words like University, College, Institute
    """
    if not raw_name:
        return ''
    # Trim and collapse multiple spaces
    normalized = ' '.join(raw_name.strip().split())
    # Convert to uppercase for consistent comparison
    return normalized.upper()


def validate_indian_state(state_value):
    """
    Validate that a state value is a valid Indian State or Union Territory.

    Args:
        state_value: The state value to validate

    Returns:
        tuple: (is_valid, normalized_state)
        - is_valid: Boolean indicating if the state is valid
        - normalized_state: The properly-cased state name if valid, None otherwise

    Example:
        >>> validate_indian_state('maharashtra')
        (True, 'Maharashtra')
        >>> validate_indian_state('invalid state')
        (False, None)
    """
    if not state_value:
        return False, None

    # Normalize input for comparison (case-insensitive)
    state_normalized = state_value.strip().lower()

    for valid_state in INDIA_REGIONS:
        if valid_state.lower() == state_normalized:
            return True, valid_state

    return False, None


def get_india_regions():
    """
    Return the list of all Indian States and Union Territories.

    Returns:
        list: List of 36 Indian regions (28 States + 8 Union Territories)
    """
    return INDIA_REGIONS.copy()


def get_or_create_college(raw_name, city=None, state=None):
    """
    Get or create a College entity with normalization.

    Args:
        raw_name: Raw college name input from user
        city: Optional city name
        state: Optional state name

    Returns:
        College instance or None (only if raw_name is empty)

    Logic:
        - Normalize raw_name
        - Query by normalized_name first (unique constraint)
        - If exists → update city/state if needed and return
        - Else → create new College (always returns College, never None)
    """
    from .models import College
    from django.db import IntegrityError, transaction
    from django.utils.text import slugify

    if not raw_name or not raw_name.strip():
        print(f"COLLEGE: empty name provided")
        return None

    normalized = normalize_college_name(raw_name)
    city_clean = city.strip() if city and city.strip() else None
    state_clean = state.strip() if state and state.strip() else None

    print(f"COLLEGE LOOKUP: name='{raw_name}', city='{city_clean}', state='{state_clean}', normalized='{normalized}'")

    # Try to find existing college by normalized_name (unique field)
    college = College.objects.filter(normalized_name=normalized).first()

    if college:
        # Update city/state if provided and different
        updated = False
        if city_clean and college.city != city_clean:
            college.city = city_clean
            updated = True
        if state_clean and college.state != state_clean:
            college.state = state_clean
            updated = True
        if updated:
            college.save()
        print(f"COLLEGE FOUND: {college.name} (id={college.id})")
        return college

    # Create new college atomically
    display_name = ' '.join(raw_name.strip().split())
    slug = slugify(display_name)

    try:
        with transaction.atomic():
            college = College.objects.create(
                name=display_name.title(),
                normalized_name=normalized,
                slug=slug,
                city=city_clean,
                state=state_clean,
                is_verified=False
            )
            print(f"COLLEGE CREATED: {college.name} (id={college.id}, slug='{slug}')")
            return college
    except IntegrityError as e:
        print(f"COLLEGE IntegrityError: {e}")
        # Race condition - another request created it, fetch and return
        college = College.objects.filter(normalized_name=normalized).first()
        if college:
            print(f"COLLEGE FETCHED AFTER RACE: {college.name} (id={college.id})")
            return college
        # Last resort: try by slug
        college = College.objects.filter(slug=slug).first()
        if college:
            print(f"COLLEGE FETCHED BY SLUG: {college.name} (id={college.id})")
            return college
        print(f"COLLEGE: FAILED TO CREATE OR FIND - returning None")
        return None



