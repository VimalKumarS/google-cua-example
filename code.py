import os
import time
from typing import Any, List, Tuple
from playwright.sync_api import sync_playwright

from google import genai
from google.genai import types
from google.genai.types import Content, Part

client = genai.Client(api_key='')

# Constants for screen dimensions
SCREEN_WIDTH = 1440
SCREEN_HEIGHT = 900

# Setup Playwright
print("Initializing browser...")
playwright = sync_playwright().start()
browser = playwright.chromium.launch(headless=False)
context = browser.new_context(viewport={"width": SCREEN_WIDTH, "height": SCREEN_HEIGHT})
context.tracing.start(
    screenshots=True,    # Captures screenshots for the timeline
    snapshots=True,      # Captures full DOM state for each action
    sources=True         # Includes your source code in the trace
)
page = context.new_page()

def denormalize_x(x: int, screen_width: int) -> int:
    """Convert normalized x coordinate (0-1000) to actual pixel coordinate."""
    return int(x / 1000 * screen_width)

def denormalize_y(y: int, screen_height: int) -> int:
    """Convert normalized y coordinate (0-1000) to actual pixel coordinate."""
    return int(y / 1000 * screen_height)


def close_popups(page):
    """
    Attempts to close common full-screen popups or overlays.
    """
    # Common selectors for close buttons on e-commerce sites
    common_close_selectors = [
        "button[aria-label='Close']",
        "button[class*='close']",
        ".close-button",
        "div[class*='close']",
        "svg[class*='close']",
        "#close-button",
        "button:has-text('No Thanks')",
        "a:has-text('No Thanks')"
    ]

    print("  -> Checking for popups...")
    for selector in common_close_selectors:
        try:
            if page.locator(selector).is_visible(timeout=500):
                print(f"     Found popup close button: {selector}")
                page.locator(selector).click()
                time.sleep(1)  # Wait for animation
        except Exception:
            pass

def execute_function_calls(candidate, page, screen_width, screen_height):
    results = []
    function_calls = []

    if not candidate.content or not candidate.content.parts:
        return results

    for part in candidate.content.parts:
        if part.function_call:
            function_calls.append(part.function_call)

    # for function_call in function_calls:
    for part in candidate.content.parts:
        if part.function_call:
            function_call = part.function_call
            action_result = {}
            fname = function_call.name
            args = function_call.args
            print(f"  -> Executing: {fname}")
            safety_decision = getattr(part, 'safety_decision', None) or getattr(function_call, 'safety_decision', None)
            print(f"  -> Executing: {fname}")

            try:
                if fname == "open_web_browser":
                    pass # Already open
                elif fname == "click_at":
                    actual_x = denormalize_x(args["x"], screen_width)
                    actual_y = denormalize_y(args["y"], screen_height)
                    page.mouse.move(actual_x, actual_y, steps=10)
                    page.mouse.click(actual_x, actual_y)
                elif fname == "type_text_at":
                    actual_x = denormalize_x(args["x"], screen_width)
                    actual_y = denormalize_y(args["y"], screen_height)
                    text = args["text"]
                    press_enter = args.get("press_enter", False)

                    page.mouse.click(actual_x, actual_y)
                    # Simple clear (Command+A, Backspace for Mac)
                    page.keyboard.press("Meta+A")
                    page.keyboard.press("Backspace")
                    page.keyboard.type(text)
                    if press_enter:
                        page.keyboard.press("Enter")
                elif fname == "scroll_at":
                    # Scroll a specific element under the mouse
                    actual_x = denormalize_x(args["x"], screen_width)
                    actual_y = denormalize_y(args["y"], screen_height)
                    dx = args.get("delta_x", 0)
                    dy = args.get("delta_y", 0)

                    # Move mouse to location first so wheel event targets the right element
                    page.mouse.move(actual_x, actual_y)
                    page.mouse.wheel(dx, dy)
                    print(f"     Scrolled at ({actual_x},{actual_y}) by ({dx}, {dy})")
                elif fname == "scroll_document":
                    # Global page scroll
                    direction = args.get("direction", "down").lower()
                    magnitude = int(args.get("magnitude", 0))

                    # Convert to X/Y deltas for Playwright
                    dx = 0
                    dy = 0

                    if direction == "down":
                        dy = magnitude
                    elif direction == "up":
                        dy = -magnitude
                    elif direction == "right":
                        dx = magnitude
                    elif direction == "left":
                        dx = -magnitude

                    print(f"     Scrolling {direction} by {magnitude} pixels...")
                    page.mouse.wheel(dx, dy)
                elif fname == "scroll_down":
                    # Logic to scroll incrementally
                    print("     Scrolling page...")
                    page.mouse.wheel(0, 500)  # Scroll down 500 pixels
                    time.sleep(1)
                else:
                    print(f"Warning: Unimplemented or custom function {fname}")

                # Wait for potential navigations/renders
                page.wait_for_load_state(timeout=5000)
                time.sleep(1)

            except Exception as e:
                print(f"Error executing {fname}: {e}")
                action_result = {"error": str(e)}

            results.append({
                    "call": function_call,
                    "result": action_result,
                    "safety_decision": safety_decision
                })

    return results

def get_function_responses(page, results,safety_decisions):
    screenshot_bytes = page.screenshot(type="png")
    current_url = page.url
    function_responses = []
    parts = []
    for item in results:
        call = item["call"]
        result = item["result"]
        safety_decision = item["safety_decision"]
        response_data = {"url": current_url}
        response_data.update(result)

        # function_responses.append(
        #     types.FunctionResponse(
        #         name=call.name,
        #         response=response_data,
        #         id = call.id,
        #         parts=[types.FunctionResponsePart(
        #                 inline_data=types.FunctionResponseBlob(
        #                     mime_type="image/png",
        #                     data=screenshot_bytes))
        #         ]
        #     )
        # )
        response_parts = [
            types.FunctionResponsePart(
                inline_data=types.FunctionResponseBlob(
                    mime_type="image/png",
                    data=screenshot_bytes
                )
            )
        ]

        # 3. IF Safety Decision existed, we MUST add a text acknowledgment part
        if safety_decision:
            print(f"Acknowledging safety decision for {call.name} (ID: {call.id})")
            response_parts.append(
                types.FunctionResponsePart(
                    text=f"Safety decision acknowledged for {call.name}."
                )
            )

        function_responses.append(
            types.FunctionResponse(
                name=call.name,
                id=call.id,  # <--- CRITICAL: API REQUIRES THIS ID
                response=response_data,
                parts=response_parts
            )
        )
    return function_responses

OUTPUT_DIR = "screenshots"

# Create output directory for screenshots
os.makedirs(OUTPUT_DIR, exist_ok=True)
safety_decisions = {}
try:
    # Go to initial page
    page.goto("https://ninewest.com/")

    time.sleep(3)  # Initial load wait

    # 2. Attempt to close initial popups (often happen on load)
    close_popups(page)

    # Configure the model (From Step 1)
    config = types.GenerateContentConfig(
        tools=[types.Tool(computer_use=types.ComputerUse(
            environment=types.Environment.ENVIRONMENT_BROWSER
        ))],
        thinking_config=types.ThinkingConfig(include_thoughts=True),
    )
    target_url = "ninewest.com"
    # Initialize history
    initial_screenshot = page.screenshot(type="png")
    page.screenshot(path=f"{OUTPUT_DIR}/step_0_start.png")
    USER_PROMPT = "Go to https://ninewest.com/ and look for promo or discount text. close any popup,  scroll all part of page to extract promo or disount code. "
    # USER_PROMPT = (
    #     f"Go to {target_url}. Check the entire page for promo codes or discount text. "
    #     "If you see a popup, close it. Scroll down incrementally to the very bottom "
    #     "to ensure you see all footer banners. Extract any codes found."
    # )
    USER_PROMPT = (
        "Go to ninewest.com. "
        "STEP 1: Check the screen for any popups, email sign-up boxes, or overlays. "
        "If a popup exists, find the 'X' or 'Close' button and use 'click_at' to close it. "
        "STEP 2: Once the view is clear, scroll down the page incrementally in 500-pixel steps. "
        "STEP 3: At each scroll position, look for promo codes or discount banners. "
        "Repeat until you reach the bottom of the page. Take a screenshot after every click or scroll."
    )
    print(f"Goal: {USER_PROMPT}")

    contents = [
        Content(role="user", parts=[
            Part(text=USER_PROMPT),
            Part.from_bytes(data=initial_screenshot, mime_type='image/png')
        ])
    ]

    # Agent Loop
    turn_limit = 15
    for i in range(turn_limit):
        print(f"\n--- Turn {i+1} ---")
        print("Thinking...")
        screenshot_path = f"{OUTPUT_DIR}/step_{i + 1}_input.png"
        page.screenshot(path=screenshot_path)
        print(f"Captured state to {screenshot_path}")
        response = client.models.generate_content(
            model='gemini-2.5-computer-use-preview-10-2025',
            contents=contents,
            config=config,
        )
        print(response)
        candidate = response.candidates[0]
        contents.append(candidate.content)
        safety_decisions = {}
        # for part in candidate.content.parts:
        #     if part.function_call:
        #         # Check if this specific call has a safety decision attached
        #         # Note: The structure may vary slightly by SDK version
        #         if hasattr(part, 'safety_decision') and part.safety_decision:
        #             safety_decisions[part.function_call.name] = part.safety_decision

        has_function_calls = any(part.function_call for part in candidate.content.parts)
        if not has_function_calls:
            text_response = " ".join([part.text for part in candidate.content.parts if part.text])
            print("Agent finished:", text_response)
            break

        print("Executing actions...")
        results = execute_function_calls(candidate, page, SCREEN_WIDTH, SCREEN_HEIGHT)

        print("Capturing state...")
        function_responses = get_function_responses(page, results,safety_decisions)

        contents.append(
            Content(role="user", parts=[Part(function_response=fr) for fr in function_responses])
        )

finally:
    # Cleanup
    print("\nClosing browser...")
    context.tracing.stop(path="trace.zip")
    browser.close()
    playwright.stop()