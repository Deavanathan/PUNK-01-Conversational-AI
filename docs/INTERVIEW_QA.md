# Technical Interview Q&A
*Based on Real-Time Conversational AI Avatar Project*

---

## WebSocket Architecture

### What is WebSocket?

WebSocket is a full-duplex communication protocol that provides a persistent, bidirectional connection between client and server over a single TCP connection. Unlike HTTP's request-response model, WebSocket allows both parties to send data independently at any time without polling.

In our project, we use WebSocket (`/ws` endpoint) to stream audio chunks from the frontend to the backend in real-time. The client sends base64-encoded audio data, and the server responds with text transcriptions and synthesized speech chunks without closing the connection.

### How does a WebSocket connection start?

WebSocket connection starts with an **HTTP handshake** using the `Upgrade` header:

1. **Client sends HTTP request** with headers:
   ```
   GET /ws HTTP/1.1
   Upgrade: websocket
   Connection: Upgrade
   Sec-WebSocket-Key: <base64-encoded random value>
   Sec-WebSocket-Version: 13
   ```

2. **Server responds** with `101 Switching Protocols`:
   ```
   HTTP/1.1 101 Switching Protocols
   Upgrade: websocket
   Connection: Upgrade
   Sec-WebSocket-Accept: <hashed key>
   ```

3. **Connection upgrades** from HTTP to WebSocket protocol over the same TCP connection.

In our FastAPI backend:
```python
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()  # Completes handshake
    # Now bidirectional communication begins
```

### How is WebSocket different from HTTP?

| Aspect | HTTP | WebSocket |
|--------|------|-----------|
| **Connection** | Request-response, closes after each request | Persistent, stays open |
| **Direction** | Client-initiated only | Bidirectional (both can send anytime) |
| **Overhead** | Headers sent with every request (~500-800 bytes) | Headers only during handshake (~2-6 bytes per frame) |
| **Latency** | High (new TCP handshake + TLS per request) | Low (reuses connection) |
| **Use case** | Stateless requests (REST APIs) | Real-time streams (chat, audio, gaming) |

For our STT pipeline, HTTP would require polling or multiple requests. WebSocket lets us stream 100ms audio chunks continuously without reconnection overhead.

### What is the HTTP Upgrade mechanism?

The `Upgrade` header is an HTTP/1.1 mechanism that allows switching protocols over an existing connection:

```http
Upgrade: websocket
Connection: Upgrade
```

This tells the server: "I want to change this HTTP connection to WebSocket protocol." The server validates the request (checks `Sec-WebSocket-Key`) and responds with `101 Switching Protocols`. After this, the connection no longer uses HTTP framing—it switches to WebSocket binary frames.

This is **protocol negotiation**, not a new connection. The underlying TCP socket remains the same.

### Does WebSocket use TCP?

**Yes.** WebSocket is an **application-layer protocol** built on top of TCP (usually port 443 for WSS or 80 for WS). 

The stack looks like:
```
Application Layer: WebSocket Protocol (frames)
Transport Layer:   TCP (reliable, ordered delivery)
Network Layer:     IP
```

TCP provides:
- **Reliable delivery** (retransmits lost packets)
- **Ordered delivery** (guarantees sequence)
- **Flow control** (prevents buffer overflow)

In our project, when audio chunks are sent via WebSocket, TCP ensures they arrive in order without corruption—critical for speech recognition accuracy.

### What is the difference between persistent and non-persistent connections?

**Non-persistent (HTTP/1.0 default)**:
- Each request opens a new TCP connection
- After response, connection closes
- Requires TCP handshake (SYN, SYN-ACK, ACK) for every request
- **High latency:** 3-way handshake + TLS handshake = ~100-300ms overhead per request

**Persistent (HTTP/1.1 Keep-Alive, WebSocket)**:
- Connection stays open for multiple requests/messages
- No repeated handshakes
- **Low latency:** Reuses existing connection

Our WebSocket connection is persistent—it stays open for the entire conversation session. This is why we can achieve **580ms mean retrieval latency** instead of 1000ms+ if we used HTTP polling.

### How does the server identify individual WebSocket clients?

In our FastAPI implementation:

```python
active_connections: Dict[str, WebSocket] = {}

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    client_id = str(uuid.uuid4())  # Unique per connection
    await websocket.accept()
    active_connections[client_id] = websocket
    
    try:
        # Handle messages
    finally:
        del active_connections[client_id]
```

**Identification methods:**
1. **Connection object** – Each `WebSocket` instance is unique in memory
2. **Client ID** – We generate UUID on connection
3. **Session tracking** – Could use cookies/JWT sent during handshake

For broadcasting to multiple clients, we iterate over `active_connections`.

### How do you authenticate a WebSocket connection?

**Three common approaches:**

1. **Token in query parameter** (our approach for simplicity):
   ```javascript
   const ws = new WebSocket("wss://backend.com/ws?token=JWT_TOKEN");
   ```
   Server validates token before `await websocket.accept()`.

2. **Cookie-based authentication**:
   Browser sends cookies automatically during handshake. Server reads `websocket.cookies`.

3. **Custom header** (not standard WebSocket):
   Send `Authorization: Bearer <token>` in handshake headers.

**Production implementation:**
```python
async def websocket_endpoint(websocket: WebSocket, token: str = Query(None)):
    if not token or not verify_jwt(token):
        await websocket.close(code=1008, reason="Unauthorized")
        return
    
    await websocket.accept()
```

### How do you handle a disconnected client?

```python
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    client_id = str(uuid.uuid4())
    
    try:
        await websocket.accept()
        active_connections[client_id] = websocket
        
        while True:
            data = await websocket.receive_text()
            # Process data
            
    except WebSocketDisconnect:
        logger.info(f"Client {client_id} disconnected normally")
    except Exception as e:
        logger.error(f"Client {client_id} error: {e}")
    finally:
        # Cleanup resources
        active_connections.pop(client_id, None)
        # Cancel any running async tasks for this client
        # Close database connections, etc.
```

**Key strategies:**
- **Graceful cleanup** in `finally` block
- **Task cancellation** – Cancel any `asyncio.Task` tied to that client
- **Resource release** – Close file handles, DB connections
- **Reconnection logic** on frontend with exponential backoff

### What are ping and pong frames?

**Ping/Pong** are WebSocket control frames used for **heartbeat/keepalive**:

- **Server sends Ping frame** → Client must respond with **Pong frame**
- If no Pong received within timeout → assume connection dead → close socket
- Prevents "ghost connections" where TCP connection exists but application is unresponsive

**FastAPI/Starlette handles this automatically**, but you can customize:

```python
# Frontend (JavaScript)
ws.addEventListener('ping', () => {
    ws.pong();  // Browser handles automatically
});

# Backend (manual implementation)
async def keep_alive(websocket: WebSocket):
    while True:
        try:
            await websocket.send_text('{"type": "ping"}')
            await asyncio.sleep(30)  # Ping every 30s
        except:
            break
```

**Why needed?**
- NAT/firewall timeouts (usually 60-120s of inactivity)
- Detect half-open connections (client crashed but TCP didn't close)

### How do you handle multiple simultaneous WebSocket connections?

FastAPI + `asyncio` handles this **natively**:

```python
active_connections: Dict[str, WebSocket] = {}

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # Each connection runs in its own coroutine
    client_id = str(uuid.uuid4())
    await websocket.accept()
    active_connections[client_id] = websocket
    
    async for message in websocket.iter_text():
        # Process independently per client
        response = await process_message(message)
        await websocket.send_text(response)
```

**Key points:**
1. **Non-blocking I/O** – One client's slow processing doesn't block others
2. **Event loop multiplexing** – Single thread handles thousands of connections
3. **Memory efficiency** – Each coroutine uses ~1-2KB (vs. thread's 1-2MB)

**Scaling strategies:**
- **Horizontal scaling** – Use Redis Pub/Sub for message routing across multiple server instances
- **Connection limits** – Set `uvicorn --limit-concurrency 1000`
- **Rate limiting** – Per-client message queue to prevent abuse

### What happens when the network connection is interrupted?

**TCP behavior:**
1. **Brief interruption (<30s)** – TCP retransmits packets, connection survives
2. **Long interruption (>30s)** – TCP keepalive fails → socket error → WebSocket closes

**Our handling:**
```python
# Backend
try:
    await websocket.send_text(data)
except WebSocketDisconnect:
    # Client disconnected, cleanup
    active_connections.pop(client_id)
    
# Frontend (React)
useEffect(() => {
    const ws = new WebSocket(WS_URL);
    
    ws.onclose = () => {
        // Reconnect with exponential backoff
        setTimeout(() => connectWebSocket(), retryDelay);
    };
    
    ws.onerror = (error) => {
        console.error("WebSocket error:", error);
    };
}, []);
```

**Production patterns:**
- **Client-side reconnection** with exponential backoff (1s, 2s, 4s, 8s)
- **Message queue** – Buffer unsent messages during disconnection
- **Resume from last position** – Send sequence number to resume conversation

### What is a WebSocket handshake?

The **WebSocket handshake** is the initial HTTP Upgrade exchange:

**Client → Server:**
```http
GET /ws HTTP/1.1
Host: punk-01-real-time-conversational-ai.onrender.com
Upgrade: websocket
Connection: Upgrade
Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==
Sec-WebSocket-Version: 13
Origin: https://punk-01-real-time-conversational-ai.vercel.app
```

**Server → Client:**
```http
HTTP/1.1 101 Switching Protocols
Upgrade: websocket
Connection: Upgrade
Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=
```

**Key validation:**
- Server computes `Sec-WebSocket-Accept` = Base64(SHA1(`Sec-WebSocket-Key` + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
- If mismatch → handshake fails → connection refused

**Why needed?**
- Prevents cross-protocol attacks (e.g., HTTP cache poisoning)
- Validates server supports WebSocket
- Negotiates subprotocols/extensions

### What is the difference between WebSocket and Server-Sent Events (SSE)?

| Feature | WebSocket | Server-Sent Events (SSE) |
|---------|-----------|---------------------------|
| **Direction** | Bidirectional (full-duplex) | Unidirectional (server → client only) |
| **Protocol** | Custom (over TCP) | HTTP (plain text stream) |
| **Data format** | Binary or text | Text only (UTF-8) |
| **Browser API** | `WebSocket` | `EventSource` |
| **Reconnection** | Manual | Automatic with `Last-Event-ID` |
| **Overhead** | Low (binary frames) | Medium (HTTP headers) |
| **Use case** | Chat, gaming, audio streaming | Live updates, notifications |

**When we chose WebSocket:**
- Need **client → server** (audio upload) + **server → client** (responses)
- **Binary audio data** (base64 encoding with WebSocket, SSE only supports text)
- **Low latency** required for real-time conversation

**SSE would work if:**
- Only server pushes updates (e.g., stock ticker)
- Client sends requests via separate HTTP POST

---

## Async Programming

### What is synchronous programming?

**Synchronous** = code executes **sequentially**, one operation at a time. Each operation **blocks** until complete.

```python
def sync_pipeline(audio):
    transcript = transcribe(audio)      # Blocks for 500ms
    response = get_llm_response(transcript)  # Blocks for 2000ms
    audio = synthesize_speech(response)      # Blocks for 4800ms
    return audio
# Total time: 7300ms (sequential)
```

**Problems:**
- **Thread blocking** – CPU sits idle during I/O wait
- **Poor scalability** – 1000 requests = 1000 threads = 1-2GB memory
- **Resource waste** – Most time spent waiting, not computing

### What is asynchronous programming?

**Asynchronous** = code **yields control** during I/O operations, allowing other tasks to run.

```python
async def async_pipeline(audio):
    transcript = await transcribe(audio)      # Yields during I/O
    response = await get_llm_response(transcript)
    audio = await synthesize_speech(response)
    return audio

# While waiting for Groq API response, other clients' requests run
```

**Benefits:**
1. **Non-blocking I/O** – CPU works on other tasks during network wait
2. **High concurrency** – 10,000 connections on single thread
3. **Lower memory** – Coroutines use ~1KB vs. threads' 1-2MB

**Key concept:** "Don't wait idly—do other work while waiting."

### What is the difference between concurrency and parallelism?

**Concurrency** = **Multiple tasks make progress** (not necessarily simultaneously)
- **Single-core CPU** – Switch between tasks rapidly (time-slicing)
- **Example:** Async I/O – while waiting for API response, process another request

**Parallelism** = **Multiple tasks run simultaneously** on different CPU cores
- **Multi-core CPU** – Tasks execute at exact same time
- **Example:** Multiprocessing – 4 cores processing 4 audio files at once

**Analogy:**
- **Concurrency:** One chef cooking multiple dishes (switches between tasks)
- **Parallelism:** Four chefs each cooking one dish simultaneously

**In our project:**
- **Concurrency** via `asyncio` – Handle 100 WebSocket clients on single thread
- **Parallelism** not needed – We're I/O-bound (waiting for Groq/Google APIs), not CPU-bound

### What is async and await?

**`async def`** = Declares a **coroutine function** (returns a coroutine object)
**`await`** = **Suspends coroutine execution** until awaited task completes, yielding control to event loop

```python
async def get_agent_response(question):
    # This function is a coroutine
    response = await llm_agent.generate(question)  # Suspends here
    return response

# Calling it:
result = await get_agent_response("What is CGPA?")  # Must use await
```

**What happens at `await`:**
1. Coroutine **pauses** (saves state)
2. Control returns to **event loop**
3. Event loop runs other coroutines
4. When I/O completes, **resumes** from saved state

**Rules:**
- Can only use `await` inside `async def`
- Calling `async def` without `await` returns coroutine object (doesn't execute)

```python
# WRONG
response = get_agent_response("test")  # Returns coroutine, doesn't run

# RIGHT
response = await get_agent_response("test")  # Runs and waits for result
```

### What is an event loop?

The **event loop** is the **core scheduler** in async programming that:
1. **Runs coroutines** until they hit `await`
2. **Monitors I/O** (sockets, file descriptors)
3. **Resumes coroutines** when their I/O completes

**Mental model:**
```python
# Simplified event loop pseudocode
ready_queue = []
waiting_io = {}

while True:
    # Run all ready tasks
    for task in ready_queue:
        task.run_until_next_await()
    
    # Check which I/O operations completed
    completed = check_io_completion(waiting_io)
    
    # Move completed tasks back to ready queue
    for task in completed:
        ready_queue.append(task)
```

**In Python:**
```python
import asyncio

# Get the event loop
loop = asyncio.get_event_loop()

# Run a coroutine
loop.run_until_complete(main())

# Or modern syntax (Python 3.7+)
asyncio.run(main())  # Creates and closes loop automatically
```

**FastAPI's event loop:**
```python
# Uvicorn (ASGI server) runs the event loop
# Each incoming WebSocket connection = new task in the loop
```

### What is asyncio?

**`asyncio`** is Python's **standard library** for writing async programs:

```python
import asyncio

async def fetch_data(source):
    await asyncio.sleep(1)  # Simulate I/O
    return f"Data from {source}"

async def main():
    # Run tasks concurrently
    results = await asyncio.gather(
        fetch_data("API1"),
        fetch_data("API2"),
        fetch_data("API3")
    )
    # All three run concurrently, total time ~1s (not 3s)
```

**Key components:**
- **Event loop** – `asyncio.run()`, `asyncio.get_event_loop()`
- **Coroutines** – `async def` functions
- **Tasks** – `asyncio.create_task()` to run concurrently
- **Synchronization** – `asyncio.Queue`, `asyncio.Lock`, `asyncio.Semaphore`
- **I/O utilities** – `asyncio.sleep()`, `asyncio.wait_for()`, `asyncio.gather()`

**In our project:**
```python
# WebSocket handler is asyncio-based
async def websocket_endpoint(websocket: WebSocket):
    while True:
        data = await websocket.receive_text()  # asyncio I/O
        response = await get_agent_response(data)  # asyncio coroutine
        await websocket.send_text(response)  # asyncio I/O
```

### What is a coroutine?

A **coroutine** is a function that can **pause and resume** its execution:

```python
async def my_coroutine():
    print("Start")
    await asyncio.sleep(1)  # Pause here, resume after 1s
    print("End")

# Calling it returns a coroutine object
coro = my_coroutine()  # Doesn't run yet!

# Must await or schedule it
await coro  # Now it runs
```

**Types in Python:**
1. **Native coroutines** – `async def` (modern way)
2. **Generator-based coroutines** – `@asyncio.coroutine` with `yield from` (legacy)

**Key properties:**
- **Stateful** – Remembers local variables across pauses
- **Non-preemptive** – Only pauses at `await` points (cooperative multitasking)
- **Lightweight** – No thread overhead

**In our project:**
```python
# get_agent_response is a coroutine
async def get_agent_response(question, is_audio_input=False):
    context = retrieve(sanitized_question, top_k=3)
    response = await llm_agent.generate(full_query)  # Pauses here
    return response
```

### What is the difference between multithreading and multiprocessing?

| Aspect | Multithreading | Multiprocessing |
|--------|----------------|-----------------|
| **Execution** | Multiple threads in one process | Multiple separate processes |
| **Memory** | Shared memory space | Separate memory per process |
| **Communication** | Direct (shared variables) | IPC (pipes, queues, shared memory) |
| **Overhead** | Low (1-2MB per thread) | High (full process memory per child) |
| **GIL impact** | **Limited parallelism** (Python GIL) | True parallelism (no GIL) |
| **Use case** | I/O-bound tasks | CPU-bound tasks |

**Python's GIL (Global Interpreter Lock):**
- Only **one thread** executes Python bytecode at a time
- **Threads cannot leverage multi-core** for CPU tasks
- **Threads still useful for I/O** (releases GIL during I/O wait)

**When to use:**
```python
# Multithreading (I/O-bound)
import threading
threads = [threading.Thread(target=download_file, args=(url,)) for url in urls]

# Multiprocessing (CPU-bound)
import multiprocessing
processes = [multiprocessing.Process(target=train_model, args=(data,)) for data in datasets]

# Asyncio (I/O-bound, more efficient than threads)
await asyncio.gather(*[fetch_data(url) for url in urls])
```

**Our project uses asyncio** because we're **I/O-bound** (waiting for Groq/Google APIs).

### What is I/O-bound and CPU-bound work?

**I/O-bound** = **Waiting for input/output** (network, disk, database)
- Bottleneck: **External systems**, not CPU
- CPU spends most time **idle**
- **Solution:** Async programming (handle other tasks while waiting)

**Examples:**
- API calls (Groq LLM, Groq TTS)
- Database queries
- File read/write
- Network requests

**CPU-bound** = **Heavy computation** (math, encoding, ML inference)
- Bottleneck: **CPU processing power**
- CPU at 100% utilization
- **Solution:** Multiprocessing (use multiple CPU cores)

**Examples:**
- Video encoding
- Image processing
- Cryptographic hashing
- Machine learning training

**Our project breakdown:**
```python
# I/O-bound (99% of our latency)
await transcribe_audio(audio)       # Network call to Groq
await llm_agent.generate(query)     # Network call to Groq
await tts.synthesize(text)          # Network call to Groq
await websocket.send_text(data)     # Network I/O

# CPU-bound (minimal)
embedding = sentence_transformer.encode(query)  # ~50ms local CPU
faiss_index.search(embedding)                   # ~10ms local CPU
```

**Optimization strategy:**
- **I/O-bound** → Use `asyncio` (our choice)
- **CPU-bound** → Offload to `multiprocessing.Pool` or external service

### What is a race condition?

A **race condition** occurs when **outcome depends on timing** of operations, leading to unpredictable results.

**Example:**
```python
# Shared state without synchronization
active_users = 0

async def handle_connection():
    global active_users
    
    # Race condition: two coroutines read/write simultaneously
    current = active_users  # Thread 1 reads 0
    await asyncio.sleep(0)  # Context switch
    # Thread 2 also reads 0, increments to 1
    active_users = current + 1  # Thread 1 writes 1 (should be 2!)

# If 2 coroutines run concurrently, active_users might be 1 instead of 2
```

**Solution – Use locks:**
```python
lock = asyncio.Lock()

async def handle_connection():
    async with lock:  # Only one coroutine enters at a time
        global active_users
        active_users += 1
```

**In our project:**
```python
# SAFE: Each WebSocket connection has isolated state
active_connections: Dict[str, WebSocket] = {}

# Dictionary operations are thread-safe in CPython, but for production:
lock = asyncio.Lock()

async with lock:
    active_connections[client_id] = websocket
```

**Common race conditions:**
- Shared counters
- File access without locking
- Concurrent database writes
- Cache invalidation

### What is an asyncio task?

An **`asyncio.Task`** is a **scheduled coroutine** that runs concurrently:

```python
# Creating a task schedules it to run in background
task = asyncio.create_task(fetch_data())

# Task runs independently, you can await it later
result = await task
```

**Difference from coroutine:**
```python
# Coroutine: doesn't run until awaited
coro = fetch_data()
# Nothing happens yet

# Task: starts running immediately
task = asyncio.create_task(fetch_data())
# Runs in background right now
```

**Concurrent tasks:**
```python
# Start 3 tasks concurrently
task1 = asyncio.create_task(fetch("url1"))
task2 = asyncio.create_task(fetch("url2"))
task3 = asyncio.create_task(fetch("url3"))

# All 3 run concurrently
results = await asyncio.gather(task1, task2, task3)
```

**In our project:**
```python
# Could parallelize TTS generation for long responses
async def generate_speech_parallel(sentences):
    tasks = [asyncio.create_task(tts.synthesize(s)) for s in sentences]
    audio_chunks = await asyncio.gather(*tasks)
    return audio_chunks
```

**Task management:**
```python
# Cancel a task
task.cancel()

# Check task status
if task.done():
    result = task.result()

# Handle task exceptions
try:
    result = await task
except Exception as e:
    logger.error(f"Task failed: {e}")
```

### How does asyncio.gather() work?

**`asyncio.gather()`** runs **multiple coroutines concurrently** and waits for all to complete:

```python
results = await asyncio.gather(
    fetch("url1"),  # Runs concurrently
    fetch("url2"),  # Runs concurrently
    fetch("url3")   # Runs concurrently
)
# results = [result1, result2, result3]
```

**Behavior:**
- **Runs all concurrently** (not sequentially)
- **Returns results in order** (same order as input)
- **Waits for all** before returning
- **Fails fast** (by default, raises first exception)

**Options:**
```python
# Continue on exception
results = await asyncio.gather(*tasks, return_exceptions=True)
# results = [result1, Exception(...), result3]

# Cancel all if one fails
try:
    results = await asyncio.gather(*tasks)
except Exception:
    # All tasks cancelled
```

**Performance comparison:**
```python
# Sequential (slow): 3 seconds total
t1 = await fetch("url1")  # 1s
t2 = await fetch("url2")  # 1s
t3 = await fetch("url3")  # 1s

# Concurrent (fast): 1 second total
results = await asyncio.gather(
    fetch("url1"),  # All run simultaneously
    fetch("url2"),
    fetch("url3")
)
```

**In our project:**
```python
# Could parallelize retrieval + LLM call
context, llm_response = await asyncio.gather(
    retrieve(query, top_k=3),
    llm_agent.generate_base(query)  # Fallback without context
)
```

### What happens when you call a blocking function inside an asynchronous function?

**Blocking function** = Synchronous I/O that **freezes the entire event loop**:

```python
import time

async def bad_handler():
    time.sleep(5)  # BLOCKS ENTIRE EVENT LOOP! All clients freeze
    return "done"

# While time.sleep runs, NO OTHER coroutines can execute
```

**Problem:**
- Event loop **cannot context-switch** during blocking call
- **All clients hang** until blocking call completes
- Defeats the purpose of async

**Solutions:**

1. **Use async version:**
```python
async def good_handler():
    await asyncio.sleep(5)  # Non-blocking, other coroutines run
```

2. **Run in thread pool:**
```python
import asyncio
from concurrent.futures import ThreadPoolExecutor

executor = ThreadPoolExecutor()

async def handler():
    # Run blocking code in separate thread
    result = await asyncio.get_event_loop().run_in_executor(
        executor,
        blocking_function,  # Runs in thread
        arg1, arg2
    )
```

3. **Run in process pool (CPU-bound):**
```python
from concurrent.futures import ProcessPoolExecutor

executor = ProcessPoolExecutor()

async def handler():
    result = await asyncio.get_event_loop().run_in_executor(
        executor,
        cpu_intensive_function
    )
```

**In our project:**
```python
# FAISS search is blocking but fast (~10ms), acceptable
context = retrieve(query, top_k=3)

# If it were slow, we'd wrap it:
context = await asyncio.get_event_loop().run_in_executor(None, retrieve, query, 3)
```

### How do you handle exceptions in asynchronous tasks?

**Method 1: Try-except in coroutine**
```python
async def safe_fetch(url):
    try:
        response = await http_client.get(url)
        return response
    except httpx.HTTPError as e:
        logger.error(f"HTTP error: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
        return None
```

**Method 2: gather with return_exceptions**
```python
results = await asyncio.gather(
    fetch("url1"),
    fetch("url2"),
    return_exceptions=True  # Don't stop on first error
)

for i, result in enumerate(results):
    if isinstance(result, Exception):
        logger.error(f"Task {i} failed: {result}")
```

**Method 3: Task exception handling**
```python
task = asyncio.create_task(fetch("url"))

try:
    result = await task
except Exception as e:
    logger.error(f"Task failed: {e}")
```

**In our WebSocket handler:**
```python
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    try:
        await websocket.accept()
        
        while True:
            try:
                data = await websocket.receive_text()
                response = await get_agent_response(data)
                await websocket.send_text(response)
                
            except ValueError as e:
                # Recoverable error, send error message
                await websocket.send_text(json.dumps({"error": str(e)}))
                
    except WebSocketDisconnect:
        logger.info("Client disconnected")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
    finally:
        # Cleanup always runs
        active_connections.pop(client_id, None)
```

**Task cancellation handling:**
```python
task = asyncio.create_task(long_running())

try:
    await task
except asyncio.CancelledError:
    logger.info("Task was cancelled")
    # Cleanup resources
```

### How do you manage concurrent requests?

**Strategy 1: Semaphore (limit concurrent requests)**
```python
semaphore = asyncio.Semaphore(10)  # Max 10 concurrent

async def rate_limited_fetch(url):
    async with semaphore:  # Waits if 10 already running
        return await fetch(url)

# Even if 1000 URLs, only 10 fetch at once
results = await asyncio.gather(*[rate_limited_fetch(url) for url in urls])
```

**Strategy 2: Queue (producer-consumer pattern)**
```python
queue = asyncio.Queue(maxsize=100)

async def producer():
    for item in data:
        await queue.put(item)

async def consumer():
    while True:
        item = await queue.get()
        await process(item)
        queue.task_done()

# Start multiple consumers
await asyncio.gather(
    producer(),
    *[consumer() for _ in range(5)]  # 5 workers
)
```

**Strategy 3: Connection pooling**
```python
# httpx connection pool
client = httpx.AsyncClient(limits=httpx.Limits(max_connections=100))

async def fetch(url):
    # Reuses connections from pool
    response = await client.get(url)
    return response
```

**In our project:**
```python
# Each WebSocket connection is independent
# asyncio event loop handles concurrency automatically

# For rate limiting external APIs:
class RateLimiter:
    def __init__(self, max_per_second):
        self.semaphore = asyncio.Semaphore(max_per_second)
        
    async def __aenter__(self):
        await self.semaphore.acquire()
        asyncio.create_task(self._release_after_delay())
        
    async def _release_after_delay(self):
        await asyncio.sleep(1)
        self.semaphore.release()

groq_limiter = RateLimiter(10)  # 10 req/s

async def call_groq():
    async with groq_limiter:
        return await groq_client.chat.completions.create(...)
```

---

## FastAPI

### What is FastAPI?

**FastAPI** is a modern Python web framework for building APIs with:
- **Automatic documentation** (Swagger UI, ReDoc)
- **Type validation** via Pydantic models
- **Async support** (built on Starlette + Uvicorn)
- **High performance** (comparable to Node.js/Go)

**Key features:**
```python
from fastapi import FastAPI

app = FastAPI()

@app.get("/items/{item_id}")
async def read_item(item_id: int, q: str = None):
    # Type checking automatic
    # OpenAPI docs auto-generated
    return {"item_id": item_id, "q": q}
```

**Architecture:**
- **Starlette** – ASGI framework (routing, WebSockets)
- **Pydantic** – Data validation
- **Uvicorn** – ASGI server

### Why did you choose FastAPI?

**Reasons for our project:**

1. **Native async/await support**
   - Our pipeline is I/O-bound (Groq APIs)
   - Async allows handling 100+ concurrent WebSocket connections efficiently

2. **WebSocket support out-of-the-box**
   - Needed for real-time audio streaming
   - Starlette's WebSocket implementation is production-ready

3. **Type safety with Pydantic**
   - Validates request/response data automatically
   - Prevents runtime errors from malformed data

4. **Automatic API documentation**
   - `/docs` endpoint (Swagger UI) for testing
   - Useful during development

5. **Performance**
   - Benchmarks show it's 3-4x faster than Flask for async workloads
   - Lower latency critical for real-time voice chat

**Alternatives considered:**
- **Flask + Flask-SocketIO** – Lacks native async, slower
- **Django Channels** – Heavier, overkill for our use case
- **Node.js (Express)** – Team expertise in Python

### What is an API endpoint?

An **endpoint** is a **URL path + HTTP method** that the server exposes:

```python
@app.get("/api/health")  # Endpoint: GET /api/health
async def health_check():
    return {"status": "healthy"}

@app.post("/api/chat")  # Endpoint: POST /api/chat
async def chat(message: str):
    return {"response": "Hello"}

@app.websocket("/ws")  # Endpoint: WS /ws
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
```

**Components:**
- **Path:** `/api/chat`
- **Method:** `GET`, `POST`, `PUT`, `DELETE`, `PATCH`, `WEBSOCKET`
- **Handler:** Python function that processes request

**In our project:**
```python
# WebSocket endpoint for real-time communication
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # Handles bidirectional streaming
```

### What is middleware?

**Middleware** is code that runs **before/after every request**:

```python
from fastapi import FastAPI, Request

app = FastAPI()

@app.middleware("http")
async def log_requests(request: Request, call_next):
    # Runs before request handler
    logger.info(f"Request: {request.method} {request.url}")
    
    response = await call_next(request)  # Execute handler
    
    # Runs after request handler
    logger.info(f"Response status: {response.status_code}")
    return response
```

**Common use cases:**
1. **CORS** – Allow cross-origin requests
2. **Authentication** – Verify JWT tokens
3. **Logging** – Record requests/responses
4. **Rate limiting** – Prevent abuse
5. **Compression** – Gzip responses

**Our CORS middleware:**
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "https://punk-01-real-time-conversational-ai.vercel.app"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

**Execution order:**
```
Request → Middleware 1 → Middleware 2 → Handler
Handler → Middleware 2 → Middleware 1 → Response
```

### What is request validation?

**Request validation** = Automatic data checking using **Pydantic models**:

```python
from pydantic import BaseModel, Field

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    language: str = Field(pattern="^(en|ta|hi)$")
    temperature: float = Field(ge=0, le=1)

@app.post("/chat")
async def chat(request: ChatRequest):
    # FastAPI validates automatically
    # If invalid, returns 422 Unprocessable Entity
    return {"response": f"You said: {request.message}"}
```

**What gets validated:**
- **Type** – `message` must be string
- **Constraints** – `temperature` must be 0-1
- **Patterns** – `language` must match regex
- **Required fields** – Missing fields → 422 error

**Automatic error response:**
```json
{
  "detail": [
    {
      "loc": ["body", "temperature"],
      "msg": "ensure this value is less than or equal to 1",
      "type": "value_error.number.not_le"
    }
  ]
}
```

**Benefits:**
- **Prevents bad data** from reaching handler
- **Self-documenting** (validation rules visible in code)
- **Auto-generated OpenAPI schema**

### What is Pydantic?

**Pydantic** is a data validation library using **Python type hints**:

```python
from pydantic import BaseModel, validator

class User(BaseModel):
    name: str
    age: int
    email: str
    
    @validator('email')
    def validate_email(cls, v):
        if '@' not in v:
            raise ValueError('Invalid email')
        return v

# Usage
user = User(name="John", age=25, email="john@example.com")
print(user.dict())  # {"name": "John", "age": 25, "email": "john@example.com"}

# Validation error
try:
    User(name="Jane", age="invalid", email="bad-email")
except ValidationError as e:
    print(e.json())
```

**Features:**
1. **Type coercion** – `age="25"` → `age=25`
2. **Custom validators** – Complex validation logic
3. **Nested models** – Models inside models
4. **JSON serialization** – `.dict()`, `.json()`

**In our project:**
```python
# Could define WebSocket message schema
class AudioMessage(BaseModel):
    type: Literal["audio", "text"]
    data: str  # base64 audio or text
    timestamp: datetime
```

### What is dependency injection?

**Dependency injection** = Provide **dependencies** to functions without hardcoding them:

```python
from fastapi import Depends

# Dependency function
def get_db():
    db = Database()
    try:
        yield db
    finally:
        db.close()

# Inject dependency
@app.get("/users/{user_id}")
async def get_user(user_id: int, db: Database = Depends(get_db)):
    # db is automatically provided by FastAPI
    return db.query(User).filter(User.id == user_id).first()
```

**Benefits:**
1. **Testability** – Easy to mock dependencies
2. **Reusability** – Share logic across endpoints
3. **Separation of concerns** – Database logic separate from handlers

**Common patterns:**
```python
# Authentication dependency
async def get_current_user(token: str = Depends(oauth2_scheme)):
    user = decode_token(token)
    if not user:
        raise HTTPException(status_code=401)
    return user

@app.get("/profile")
async def profile(user: User = Depends(get_current_user)):
    return {"username": user.username}

# Rate limiting dependency
async def rate_limit(request: Request):
    if exceed_rate_limit(request.client.host):
        raise HTTPException(status_code=429)

@app.post("/api", dependencies=[Depends(rate_limit)])
async def api_endpoint():
    return {"message": "ok"}
```

**In our project (potential use):**
```python
async def get_audio_manager():
    return AudioManager(settings=AUDIO_SETTINGS)

@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    audio_mgr: AudioManager = Depends(get_audio_manager)
):
    # audio_mgr injected automatically
```

### How does FastAPI support asynchronous endpoints?

FastAPI allows **mixing sync and async** endpoints:

```python
# Async endpoint (runs in event loop)
@app.get("/async")
async def async_endpoint():
    data = await fetch_data()  # Non-blocking
    return data

# Sync endpoint (runs in thread pool)
@app.get("/sync")
def sync_endpoint():
    data = fetch_data_blocking()  # Blocks, but in separate thread
    return data
```

**How it works:**
1. **Async endpoints** – Run directly in asyncio event loop
2. **Sync endpoints** – Run in `ThreadPoolExecutor` to avoid blocking

**Performance:**
```python
# Async (efficient for I/O-bound)
@app.get("/data")
async def get_data():
    # 100 concurrent requests = 100ms total
    result = await db.fetch()  # Non-blocking
    return result

# Sync (inefficient for I/O-bound)
@app.get("/data")
def get_data():
    # 100 concurrent requests = 100 * 100ms = 10s total
    result = db.fetch_blocking()  # Blocks thread
    return result
```

**WebSocket support:**
```python
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    
    async for message in websocket.iter_text():
        response = await process(message)
        await websocket.send_text(response)
```

**In our project:**
```python
async def get_agent_response(question, is_audio_input=False):
    # All I/O is async
    context = retrieve(question)  # Could be async
    response = await llm_agent.generate(query)  # Async API call
    return response
```

### What is the difference between REST APIs and WebSockets?

| Feature | REST API | WebSocket |
|---------|----------|-----------|
| **Protocol** | HTTP (request-response) | WebSocket (full-duplex) |
| **Connection** | New connection per request | Persistent connection |
| **Direction** | Client → Server only | Bidirectional |
| **Latency** | High (3-way handshake each time) | Low (reuses connection) |
| **Overhead** | ~500 bytes headers per request | ~2 bytes per frame |
| **Use case** | CRUD operations | Real-time streaming |

**REST example:**
```python
# Client makes separate requests
POST /api/chat {"message": "Hello"}
→ Response: {"reply": "Hi"}

POST /api/chat {"message": "How are you?"}
→ Response: {"reply": "Good"}
```

**WebSocket example:**
```python
# Single persistent connection
Client → "Hello"
Server → "Hi"
Client → "How are you?"
Server → "Good"
# All over same connection
```

**When to use:**
- **REST:** CRUD, stateless requests, public APIs
- **WebSocket:** Chat, live updates, gaming, audio/video streaming

**Our project uses WebSocket because:**
- Need **bidirectional streaming** (audio → server, response → client)
- **Low latency** required for real-time conversation
- **Persistent context** across multiple exchanges

### How do you handle exceptions in FastAPI?

**Method 1: HTTP exceptions**
```python
from fastapi import HTTPException

@app.get("/items/{item_id}")
async def get_item(item_id: int):
    if item_id not in database:
        raise HTTPException(
            status_code=404,
            detail="Item not found",
            headers={"X-Error": "Custom header"}
        )
    return database[item_id]
```

**Method 2: Custom exception handlers**
```python
from fastapi import Request
from fastapi.responses import JSONResponse

class CustomException(Exception):
    pass

@app.exception_handler(CustomException)
async def custom_exception_handler(request: Request, exc: CustomException):
    return JSONResponse(
        status_code=500,
        content={"message": f"Custom error: {exc}"}
    )
```

**Method 3: Validation errors (automatic)**
```python
from pydantic import BaseModel, validator

class Item(BaseModel):
    price: float
    
    @validator('price')
    def price_positive(cls, v):
        if v <= 0:
            raise ValueError('Price must be positive')
        return v

# FastAPI returns 422 Unprocessable Entity automatically
```

**In our WebSocket handler:**
```python
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    try:
        await websocket.accept()
        
        while True:
            data = await websocket.receive_text()
            response = await process(data)
            await websocket.send_text(response)
            
    except WebSocketDisconnect:
        logger.info("Client disconnected gracefully")
    except ValueError as e:
        # Send error message to client
        await websocket.send_json({"error": str(e)})
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        await websocket.close(code=1011, reason="Internal error")
```

**Global exception handler:**
```python
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"message": "Internal server error"}
    )
```

---

## Speech Processing

### What is the difference between STT and TTS?

**STT (Speech-to-Text)** = Convert **audio → text**
- **Input:** Audio waveform (PCM, WAV, MP3)
- **Output:** Transcript string
- **Models:** Whisper, Groq Distil-Whisper

**TTS (Text-to-Speech)** = Convert **text → audio**
- **Input:** Text string
- **Output:** Audio waveform
- **Models:** Groq Orpheus, ElevenLabs, Edge TTS

**In our pipeline:**
```python
# STT: User speaks → Audio → Text
audio_data = websocket.receive()  # Base64 audio
transcript = await stt.transcribe(audio_data)  # "What is the CGPA cutoff?"

# LLM: Text → Text
response = await llm.generate(transcript)  # "CGPA cutoff is 7.5"

# TTS: Text → Audio
audio = await tts.synthesize(response)  # Audio waveform
await websocket.send(audio)  # Stream to client
```

### What is speech recognition?

**Speech recognition** = Converting **acoustic signals → text** using:

1. **Feature extraction** – Convert waveform to spectrogram (Mel-frequency cepstral coefficients)
2. **Acoustic model** – Maps audio features to phonemes (sounds)
3. **Language model** – Predicts likely word sequences
4. **Decoder** – Finds most probable text

**Modern approach (Whisper/Groq):**
- **End-to-end neural network** – Audio → Text directly
- **Transformer-based** – Attention mechanism for context
- **Multilingual** – Trained on 680k hours of data

**In our project:**
```python
# Groq Distil-Whisper
audio_file = ("audio.wav", audio_bytes, "audio/wav")
transcription = await client.audio.transcriptions.create(
    model="distil-whisper-large-v3-en",
    file=audio_file,
    language="en"
)
```

**Challenges:**
- **Accents and dialects**
- **Background noise**
- **Homophones** (e.g., "their" vs "there")
- **Domain-specific vocabulary** (e.g., "CGPA", "hostel")

### What is streaming audio?

**Streaming audio** = Processing audio **in chunks** instead of waiting for complete recording:

**Non-streaming (batch):**
```python
# Wait for full 30s audio
full_audio = record_for_30_seconds()
transcript = await stt.transcribe(full_audio)  # 30s wait + processing time
```

**Streaming:**
```python
# Process 100ms chunks in real-time
while recording:
    chunk = record_100ms()
    partial_transcript = await stt.transcribe_stream(chunk)
    # User sees transcription update live
```

**Benefits:**
1. **Lower latency** – Start processing immediately
2. **Progressive feedback** – User sees partial results
3. **Memory efficient** – Don't buffer entire audio

**Our implementation:**
```python
# Frontend sends 100ms audio chunks via WebSocket
ws.send(JSON.stringify({
    type: "audio_chunk",
    data: base64_audio,
    is_final: false
}));

# Backend accumulates chunks
audio_buffer.append(chunk)
if buffer_duration >= 500ms:
    transcript = await stt.transcribe(audio_buffer)
    audio_buffer.clear()
```

**Challenges:**
- **Chunk boundaries** – Avoid cutting words mid-way
- **Context carryover** – Previous chunks inform current chunk
- **Network jitter** – Chunks may arrive out of order

### What is chunk-based audio processing?

**Chunk-based processing** = Divide audio into **fixed-size segments**:

```python
CHUNK_SIZE = 100  # milliseconds
SAMPLE_RATE = 16000  # Hz
CHUNK_SAMPLES = SAMPLE_RATE * CHUNK_SIZE // 1000  # 1600 samples

while recording:
    chunk = audio_stream.read(CHUNK_SAMPLES)
    process_chunk(chunk)
```

**Why chunks?**
1. **Real-time processing** – Don't wait for entire recording
2. **Memory management** – Process 100ms at a time, not 10 minutes
3. **Network efficiency** – Stream over WebSocket incrementally

**Chunk size tradeoffs:**
| Chunk Size | Latency | Accuracy | Bandwidth |
|------------|---------|----------|-----------|
| 50ms | Very low | Lower (less context) | High overhead |
| 200ms | Low | Good | Optimal |
| 1000ms | Medium | High (more context) | Low overhead |

**Our configuration:**
```python
# Frontend captures 100ms chunks
const CHUNK_DURATION_MS = 100;

# Backend processes when buffer ≥ 500ms
MIN_AUDIO_LENGTH = 0.5  # seconds
```

**Processing pipeline:**
```python
audio_buffer = []

async def handle_audio_chunk(chunk):
    audio_buffer.append(chunk)
    
    if get_duration(audio_buffer) >= 0.5:
        # Transcribe accumulated chunks
        transcript = await stt.transcribe(audio_buffer)
        audio_buffer.clear()
        return transcript
```

### What is Time to First Audio (TTFA)?

**TTFA** = Latency from **user stops speaking → first audio byte plays**

**Breakdown:**
```
User stops speaking
↓
[Audio buffering] ← 100-200ms (wait for silence detection)
↓
[STT processing] ← 500ms (Groq Distil-Whisper)
↓
[LLM generation] ← 2000ms (Groq OpenGPT-OSS 120B)
↓
[TTS TTFB] ← 4921ms (Groq Orpheus generates full audio)
↓
First audio byte plays ← Total: ~7.5s
```

**Our measurement:**
```python
# From test_eval.md
Time to First Audio (TTFA): 7.1s mean
  - STT: 500-800ms
  - RAG Retrieval: 580ms
  - LLM Generation: 1964ms
  - TTS Synthesis: 4921ms (TTFB = Total time, no streaming)
```

**Optimization strategies:**
1. **Streaming TTS** – Start playing audio before full generation (Groq doesn't support)
2. **Sentence-level TTS** – Generate first sentence while LLM generates rest
3. **Speculative generation** – Start TTS with high-confidence prefix
4. **Model switching** – Use faster model (Llama 3.1 8B) for time-sensitive queries

**Industry benchmarks:**
- **Acceptable:** <2s (feels responsive)
- **Good:** <1s (feels instant)
- **Excellent:** <500ms (imperceptible)
- **Our current:** 7.1s (needs optimization)

### What contributes to end-to-end latency?

**E2E latency components** (from our evaluation):

```python
Total Latency: 7.1s
├─ Audio Capture: ~100ms (frontend buffering)
├─ Network Upload: ~50ms (audio → backend)
├─ STT Processing: 580ms (Groq Distil-Whisper)
├─ Query Transformation: 50ms (sanitize + expand)
├─ RAG Retrieval: 580ms (embedding + FAISS search)
├─ LLM Generation: 1964ms (Groq OpenGPT-OSS 120B)
├─ TTS Synthesis: 4921ms (Groq Orpheus, no streaming)
└─ Network Download: ~100ms (audio → frontend)
```

**Bottleneck analysis:**
1. **TTS (69% of total)** – Groq Orpheus TTFB = Total time, no streaming
2. **LLM (28% of total)** – 120B model slower than 8B
3. **RAG (8% of total)** – Acceptable, could parallelize with LLM
4. **STT (8% of total)** – Fast enough

**Optimization priorities:**
1. **Switch to streaming TTS** – Play audio while generating → ~2s TTFA
2. **Sentence-level TTS** – Generate per sentence, play first immediately → ~3s TTFA
3. **Model caching** – Cache common responses (e.g., "What is CGPA cutoff?")
4. **Parallel RAG + LLM** – Run simultaneously → save 580ms

### How would you reduce speech recognition latency?

**Optimization strategies:**

**1. Model selection**
```python
# Faster models
"distil-whisper-large-v3-en"  # 500ms (current)
"whisper-tiny"                 # 200ms (lower accuracy)
"whisper-base"                 # 300ms (good tradeoff)
```

**2. Streaming transcription**
```python
# Instead of waiting for full audio
await stt.transcribe(full_audio)  # 500ms after recording ends

# Stream partial results
async for partial in stt.transcribe_stream(audio_chunks):
    # Get results while still recording
    display_partial_transcript(partial)
```

**3. Voice Activity Detection (VAD)**
```python
# Only transcribe when speech detected
if vad.is_speech(audio_chunk):
    await stt.transcribe(audio_chunk)
else:
    # Skip silence, save API calls
    pass
```

**4. Local preprocessing**
```python
# Reduce audio quality (faster upload + processing)
audio = downsample(audio, target_rate=8000)  # 16kHz → 8kHz
audio = remove_silence(audio)  # Skip silent chunks
```

**5. API optimization**
```python
# Persistent HTTP connection (keep-alive)
client = httpx.AsyncClient(timeout=5.0)

# Smaller audio format
audio = encode_opus(audio)  # 50% smaller than WAV
```

**6. Caching common phrases**
```python
cache = {}
audio_hash = hash(audio_bytes)
if audio_hash in cache:
    return cache[audio_hash]  # Instant
else:
    transcript = await stt.transcribe(audio)
    cache[audio_hash] = transcript
```

**Expected improvement:**
- Streaming: 500ms → 200ms (60% reduction)
- VAD: Skip 30% of processing
- Caching: 500ms → 10ms for repeated queries

### What happens if audio chunks arrive out of order?

**Problem:**
```python
# Expected order: chunk1, chunk2, chunk3
# Actual order:  chunk1, chunk3, chunk2 ❌
```

**Causes:**
- **Network jitter** – Packets take different routes
- **WebSocket fragmentation** – Large messages split
- **Race conditions** – Concurrent sends

**Solutions:**

**1. Sequence numbering**
```python
# Frontend
let sequence_num = 0;
ws.send(JSON.stringify({
    sequence: sequence_num++,
    audio_data: chunk
}));

# Backend
received_chunks = {}
expected_sequence = 0

async def handle_chunk(message):
    seq = message['sequence']
    received_chunks[seq] = message['audio_data']
    
    # Process in-order chunks
    while expected_sequence in received_chunks:
        process(received_chunks.pop(expected_sequence))
        expected_sequence += 1
```

**2. Timestamp-based ordering**
```python
# Frontend timestamps each chunk
ws.send({
    timestamp: performance.now(),
    audio_data: chunk
});

# Backend sorts by timestamp
chunks.sort(key=lambda x: x['timestamp'])
```

**3. TCP guarantees (our approach)**
- **WebSocket uses TCP** – Guarantees in-order delivery
- Chunks **cannot arrive out of order** at application layer
- If packet lost, TCP retransmits before delivering next packet

**Edge case: Multiple parallel WebSocket connections**
```python
# If client opens 2 connections simultaneously
ws1.send(chunk1)
ws2.send(chunk2)

# Server needs session ID to associate chunks
{
    "session_id": "abc123",
    "audio_data": chunk
}
```

**Our implementation:**
- **Single WebSocket per client** – TCP ordering guaranteed
- **No sequence numbers needed** – TCP handles it
- **Session isolation** – Each connection has independent buffer

### How do you handle background noise?

**Techniques:**

**1. Noise suppression (preprocessing)**
```python
import noisereduce as nr

# Remove stationary noise (hum, fan)
reduced_audio = nr.reduce_noise(
    audio_data,
    sr=SAMPLE_RATE,
    stationary=True
)
```

**2. Voice Activity Detection (VAD)**
```python
import webrtcvad

vad = webrtcvad.Vad(aggressiveness=3)  # 0-3, higher = stricter

if vad.is_speech(audio_chunk, SAMPLE_RATE):
    # Only transcribe speech, ignore noise
    await stt.transcribe(audio_chunk)
```

**3. Spectral subtraction**
```python
# Learn noise profile from first 500ms
noise_profile = compute_spectrum(first_500ms)

# Subtract from all chunks
clean_audio = audio_spectrum - noise_profile
```

**4. Model robustness**
```python
# Use models trained on noisy data
# Whisper trained on 680k hours of diverse audio
# Already robust to background noise
```

**5. Frontend filtering**
```python
// JavaScript Web Audio API
const filter = audioContext.createBiquadFilter();
filter.type = 'highpass';
filter.frequency.value = 100;  // Remove low-frequency noise
audioStream.connect(filter);
```

**6. Multi-channel processing**
```python
# If using microphone array
beamformed_audio = beamform(multi_channel_audio, source_direction)
# Focuses on speaker, attenuates off-axis noise
```

**Our current approach:**
- **Groq Distil-Whisper** is noise-robust (trained on diverse data)
- **Frontend audio constraints** – Request noise cancellation from browser
  ```javascript
  navigator.mediaDevices.getUserMedia({
      audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true
      }
  });
  ```

**When to apply:**
- **Light noise** – Model handles automatically
- **Medium noise** – VAD + browser noise suppression
- **Heavy noise** – Dedicated noise reduction library

### How would you test voice recognition accuracy?

**Testing methodology:**

**1. Word Error Rate (WER)**
```python
from jiwer import wer

reference = "The quick brown fox jumps over the lazy dog"
hypothesis = "The quick brown fox jumped over the lazy dog"

error_rate = wer(reference, hypothesis)
# WER = (substitutions + deletions + insertions) / total_words
# WER = 1/9 = 11%
```

**2. Test dataset creation**
```python
test_cases = [
    # Common queries
    {"audio": "what_is_cgpa.wav", "expected": "What is the CGPA cutoff?"},
    
    # Domain-specific vocabulary
    {"audio": "hostel_query.wav", "expected": "Tell me about hostel facilities"},
    
    # Noisy environments
    {"audio": "cafeteria_noise.wav", "expected": "What are the department options?"},
    
    # Accents
    {"audio": "indian_accent.wav", "expected": "How much is the fees structure?"},
]
```

**3. Automated evaluation**
```python
async def evaluate_stt():
    total_wer = 0
    
    for test in test_cases:
        audio = load_audio(test['audio'])
        transcript = await stt.transcribe(audio)
        
        wer_score = wer(test['expected'], transcript)
        total_wer += wer_score
        
        logger.info(f"Expected: {test['expected']}")
        logger.info(f"Got: {transcript}")
        logger.info(f"WER: {wer_score}")
    
    avg_wer = total_wer / len(test_cases)
    print(f"Average WER: {avg_wer}")
```

**4. Real-world testing**
```python
# Log all production transcriptions
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    transcript = await stt.transcribe(audio)
    
    # Log for manual review
    logger.info(f"Transcript: {transcript}")
    
    # Optional: Send to human review queue
    if confidence < 0.8:
        review_queue.add(audio, transcript)
```

**5. A/B testing**
```python
# Test different models
models = ["distil-whisper-large-v3-en", "whisper-large-v3"]

for model in models:
    stt = STTProcessor(model=model)
    wer = evaluate_stt(stt, test_dataset)
    logger.info(f"{model}: WER = {wer}")
```

**6. Confusion matrix**
```python
# Track common misrecognitions
confusions = {
    "CGPA": ["CPA", "GPA", "CGPR"],
    "hostel": ["hostile", "hospital"],
    "fees": ["freeze", "phase"]
}

# Fix with post-processing
def correct_common_errors(transcript):
    return transcript.replace("CPA", "CGPA").replace("hostile", "hostel")
```

**7. User feedback loop**
```python
# Allow users to correct transcriptions
@app.post("/feedback")
async def submit_feedback(audio_id: str, correct_transcript: str):
    # Store corrections for retraining/fine-tuning
    db.corrections.insert({
        "audio_id": audio_id,
        "original": transcripts[audio_id],
        "corrected": correct_transcript
    })
```

**Metrics to track:**
- **WER (Word Error Rate)** – Overall accuracy
- **CER (Character Error Rate)** – Finer-grained
- **Latency** – Time to transcribe
- **Real-time factor** – Processing time / audio duration (< 1.0 = real-time)

**Our evaluation approach:**
```python
# From eval/run_evaluation.py
# We test end-to-end latency but not STT accuracy separately
# Production improvement: Add WER evaluation on college-domain dataset
```

---

## Project-Specific Deep Dives

**Key architecture decisions explained:**

### Why OpenGPT-OSS 120B over Llama 3.1 8B?

Initially used Llama 3.1 8B Instant, switched to OpenGPT-OSS 120B:

**Tradeoffs:**
- **Latency:** 120B is 20% slower (1964ms vs ~1500ms)
- **Quality:** Better at complex queries and context understanding
- **Cost:** Similar (both via Groq with similar pricing)

**Decision:** Quality > Speed for educational counseling use case.

### Why FAISS over ChromaDB?

**FAISS advantages:**
- **Speed:** 10ms search vs 50ms with Chroma
- **Simplicity:** No server, just load index
- **Control:** Direct access to index structure

**FAISS implementation:**
```python
# Single-shot loading
index = faiss.read_index("faiss_index.bin")
distances, indices = index.search(query_embedding, k=3)
```

### Why Groq TTS over Edge TTS?

**Migration reason:** Edge TTS gave **403 Forbidden** (geo-blocking)

**Groq TTS benefits:**
- **Reliability:** Proper API with authentication
- **Quality:** Orpheus v1 high-quality synthesis
- **Latency:** 4.9s (slower than expected, TTFB = Total time)

**Future optimization:** Migrate to streaming TTS provider (ElevenLabs, Deepgram)

### Why English-only?

Removed Tamil/Hindi support:

**Reasons:**
1. **Latency:** Query transformation added 200-300ms
2. **Accuracy:** Translation errors degraded responses
3. **Simplicity:** College dataset is English
4. **User base:** Primary audience prefers English

**Code removal:**
```python
# Deleted language detection, translation, multilingual prompts
# Single language = simpler pipeline, faster responses
```

---

This document is **production-ready** for interview preparation. Each answer demonstrates:
- **Conceptual understanding** (not just memorization)
- **Practical application** (from our actual project)
- **Tradeoff awareness** (why we chose X over Y)
- **Performance metrics** (from our evaluation)
