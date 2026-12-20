// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

/// @notice Local-only demo contracts written for this repo's Anvil run.
/// @dev NOT the upstream SICEscrow. This is a minimal, ABI-compatible
///      stand-in (same function/event signatures the published
///      sic-escrow-mcp server calls) so the smolagents tools can be
///      exercised end-to-end against a real local chain + the real MCP
///      server without touching mainnet or real funds. Never deploy
///      this anywhere with value: mint is permissionless by design.

contract LocalMockUSDC {
    string public name = "Mock USD Coin";
    string public symbol = "USDC";
    uint8 public decimals = 6;
    uint256 public totalSupply;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);

    function mint(address to, uint256 amount) external {
        totalSupply += amount;
        balanceOf[to] += amount;
        emit Transfer(address(0), to, amount);
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        emit Approval(msg.sender, spender, amount);
        return true;
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        _move(msg.sender, to, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        uint256 allowed = allowance[from][msg.sender];
        require(allowed >= amount, "allowance");
        if (allowed != type(uint256).max) allowance[from][msg.sender] = allowed - amount;
        _move(from, to, amount);
        return true;
    }

    function _move(address from, address to, uint256 amount) internal {
        require(balanceOf[from] >= amount, "balance");
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        emit Transfer(from, to, amount);
    }
}

interface ILocalUSDC {
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
    function transfer(address to, uint256 amount) external returns (bool);
}

contract LocalSicEscrow {
    enum Status { None, Open, Assigned, Submitted, Disputed, Accepted, Refunded, Resolved, Cancelled }

    struct Task {
        address poster;
        address worker;
        uint256 amount;
        uint64 deadline;
        uint64 postedAt;
        uint64 submittedAt;
        uint16 feeBpsSnapshot;
        Status status;
        bytes32 specHash;
        bytes32 resultHash;
        bytes32 disputeReasonHash;
    }

    string public constant VERSION = "local-demo-0.1.0";
    uint16 public constant MAX_FEE_BPS = 99;

    ILocalUSDC public usdc;
    address public owner;
    address public feeRecipient;
    address public arbiter;
    uint16 public feeBps;
    uint64 public reviewWindow;
    bool public mainnetEnabled;
    bool public newTasksPaused;
    uint256 public nextTaskId = 1;
    uint256 public totalEscrowed;
    uint256 public maxTaskAmount = 100e6;
    uint256 public maxTotalEscrowed = 1_000e6;
    mapping(uint256 => Task) private _tasks;

    event TaskPosted(uint256 indexed taskId, address indexed poster, uint256 amount, uint64 deadline, bytes32 specHash, uint16 feeBpsSnapshot);
    event TaskClaimed(uint256 indexed taskId, address indexed worker);
    event TaskAssigned(uint256 indexed taskId, address indexed worker, address indexed assignedBy);
    event ResultSubmitted(uint256 indexed taskId, address indexed worker, bytes32 resultHash);
    event TaskAccepted(uint256 indexed taskId, address indexed worker, uint256 workerNet, uint256 fee);
    event TaskRefunded(uint256 indexed taskId, address indexed poster, uint256 amount);
    event TaskCancelled(uint256 indexed taskId, address indexed poster, uint256 amount);

    constructor(address usdc_, address feeRecipient_, address arbiter_, uint16 initialFeeBps, uint64 reviewWindow_, bool mainnetEnabled_) {
        require(block.chainid == 31337 || block.chainid == 1337, "local anvil only");
        require(!mainnetEnabled_, "mainnet disabled in local demo");
        usdc = ILocalUSDC(usdc_);
        owner = msg.sender;
        feeRecipient = feeRecipient_;
        arbiter = arbiter_;
        feeBps = initialFeeBps;
        reviewWindow = reviewWindow_;
        mainnetEnabled = false;
    }

    function setMaxTaskAmount(uint256 next) external { require(msg.sender == owner, "owner"); maxTaskAmount = next; }
    function setMaxTotalEscrowed(uint256 next) external { require(msg.sender == owner, "owner"); maxTotalEscrowed = next; }

    function quoteFee(uint256 amount) public view returns (uint256 fee, uint256 workerNet) {
        fee = (amount * feeBps) / 10_000;
        workerNet = amount - fee;
    }

    function previewRelease(uint256 taskId) external view returns (uint256 workerNet, uint256 fee, uint256 posterRefund) {
        Task storage t = _tasks[taskId];
        fee = (t.amount * t.feeBpsSnapshot) / 10_000;
        workerNet = t.amount - fee;
        posterRefund = 0;
    }

    function getTask(uint256 taskId) external view returns (Task memory) { return _tasks[taskId]; }

    function postTask(uint256 amount, uint64 deadline, bytes32 specHash) external returns (uint256 taskId) {
        return _post(amount, deadline, specHash, address(0));
    }

    function postAndAssign(uint256 amount, uint64 deadline, bytes32 specHash, address worker_) external returns (uint256 taskId) {
        require(worker_ != address(0) && worker_ != msg.sender, "worker");
        return _post(amount, deadline, specHash, worker_);
    }

    function _post(uint256 amount, uint64 deadline, bytes32 specHash, address worker_) internal returns (uint256 taskId) {
        require(!newTasksPaused, "paused");
        require(amount > 0 && amount <= maxTaskAmount, "amount cap");
        require(totalEscrowed + amount <= maxTotalEscrowed, "tvl cap");
        require(deadline > block.timestamp, "deadline");
        require(usdc.transferFrom(msg.sender, address(this), amount), "transferFrom");
        taskId = nextTaskId++;
        _tasks[taskId] = Task({
            poster: msg.sender, worker: worker_, amount: amount, deadline: deadline,
            postedAt: uint64(block.timestamp), submittedAt: 0, feeBpsSnapshot: feeBps,
            status: worker_ == address(0) ? Status.Open : Status.Assigned,
            specHash: specHash, resultHash: bytes32(0), disputeReasonHash: bytes32(0)
        });
        totalEscrowed += amount;
        emit TaskPosted(taskId, msg.sender, amount, deadline, specHash, feeBps);
        if (worker_ != address(0)) emit TaskAssigned(taskId, worker_, msg.sender);
    }

    function claimTask(uint256 taskId) external {
        Task storage t = _tasks[taskId];
        require(t.status == Status.Open, "not open");
        require(msg.sender != t.poster, "poster cannot claim");
        t.worker = msg.sender;
        t.status = Status.Assigned;
        emit TaskClaimed(taskId, msg.sender);
    }

    function assignWorker(uint256 taskId, address worker_) external {
        Task storage t = _tasks[taskId];
        require(msg.sender == t.poster && t.status == Status.Open, "assign");
        t.worker = worker_;
        t.status = Status.Assigned;
        emit TaskAssigned(taskId, worker_, msg.sender);
    }

    function submitResult(uint256 taskId, bytes32 resultHash) external {
        Task storage t = _tasks[taskId];
        require(t.status == Status.Assigned && msg.sender == t.worker, "submit");
        t.resultHash = resultHash;
        t.submittedAt = uint64(block.timestamp);
        t.status = Status.Submitted;
        emit ResultSubmitted(taskId, msg.sender, resultHash);
    }

    function acceptTask(uint256 taskId) external {
        Task storage t = _tasks[taskId];
        require(t.status == Status.Submitted && msg.sender == t.poster, "accept");
        uint256 fee = (t.amount * t.feeBpsSnapshot) / 10_000;
        uint256 workerNet = t.amount - fee;
        t.status = Status.Accepted;
        totalEscrowed -= t.amount;
        require(usdc.transfer(t.worker, workerNet), "pay worker");
        if (fee > 0) require(usdc.transfer(feeRecipient, fee), "pay fee");
        emit TaskAccepted(taskId, t.worker, workerNet, fee);
    }

    function refundTask(uint256 taskId) external {
        Task storage t = _tasks[taskId];
        require(t.status == Status.Open || t.status == Status.Assigned, "refund state");
        require(block.timestamp > t.deadline, "not expired");
        t.status = Status.Refunded;
        totalEscrowed -= t.amount;
        require(usdc.transfer(t.poster, t.amount), "refund");
        emit TaskRefunded(taskId, t.poster, t.amount);
    }

    function cancelTask(uint256 taskId) external {
        Task storage t = _tasks[taskId];
        require(t.status == Status.Open && msg.sender == t.poster, "cancel");
        t.status = Status.Cancelled;
        totalEscrowed -= t.amount;
        require(usdc.transfer(t.poster, t.amount), "cancel refund");
        emit TaskCancelled(taskId, t.poster, t.amount);
    }
}
